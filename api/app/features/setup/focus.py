"""Issues in play and their words (decision 0039, flag `focus_filter`).

An issue is a verbatim span of the letter of instruction (T-06b, checked like a question) or wording the expert
types. Its words come from the pack's topics (`focus_topics.yaml`, matched by trigger) and, for an issue the pack
does not cover, from T-06c, which the expert ticks one by one. Words from the model are cleaned by code before they
are kept. Nothing here holds a pack word (rule 11) and nothing logs a word or a name (rule 6).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core import audit
from app.core.contracts.focus import on_for_case
from app.core.packs import MergedPack, focus_terms_of

MAX_WORD_LENGTH = 60  # the longest search word kept
MAX_WORD_PARTS = 6  # a longer phrase is a sentence, not a search word
MAX_WORDS = 12  # the most words kept from one model answer
_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")
_PAGE = re.compile(r"^p(\d+)w")


def _squash(text: str) -> str:
    return " ".join(text.split())


def pack_term_rows(pack: MergedPack, wording: str) -> list[tuple[str, dict[str, Any]]]:
    """(topic key, term) for every topic the wording triggers and every term of it, in pack order: a word two topics
    share comes once for each, with that topic's own attributes. Nothing is combined across topics."""
    found: list[tuple[str, dict[str, Any]]] = []
    seen: set[tuple[str, str]] = set()
    for topic in pack.focus_topics_for(wording):
        key = str(topic["key"])
        for term in focus_terms_of(topic):
            word = (key, term["text"].lower())
            if term["text"] and word not in seen:
                seen.add(word)
                found.append((key, term))
    return found


def pack_terms(pack: MergedPack, wording: str) -> list[tuple[str, str]]:
    """(topic key, word) for each distinct word of `pack_term_rows`, under the first topic that has it: the words
    that are searched."""
    found: dict[str, tuple[str, str]] = {}
    for key, term in pack_term_rows(pack, wording):
        found.setdefault(term["text"].lower(), (key, term["text"]))
    return list(found.values())


def clean_model_words(raw: Iterable[str], have: Iterable[str], names: Iterable[str]) -> list[str]:
    """The model's words as the expert sees them: whitespace collapsed; no blank, repeat, word the issue already
    has, placeholder, part of a name the case knows, sentence or over-long word; at most `MAX_WORDS`."""
    skip = {_squash(h).lower() for h in have}
    tokens = {t.lower() for name in names for t in re.split(r"\W+", name) if len(t) >= 3}
    kept: list[str] = []
    for word in raw:
        word = _squash(str(word))
        if not word or word.lower() in skip or len(word) > MAX_WORD_LENGTH:
            continue
        if len(word.split()) > MAX_WORD_PARTS or _PLACEHOLDER.search(word):
            continue
        if tokens & {t.lower() for t in re.split(r"\W+", word) if t}:
            continue
        skip.add(word.lower())
        kept.append(word)
        if len(kept) == MAX_WORDS:
            break
    return kept


def page_of(word_ids: list[str]) -> int | None:
    """The first page a cited run is on (`p2w14` is page 2)."""
    match = _PAGE.match(word_ids[0]) if word_ids else None
    return int(match.group(1)) if match else None


async def lock_numbering(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """Issues take their number one at a time per case (a lock held to the end of the transaction), so an add from a
    double tap or a second tab, or one while the letter job saves issues, never picks a number another has."""
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended('focus_issue_number:' || %s::text, 0))", (case_id,)
    )


def pack_term_id(issue_id: uuid.UUID, topic_key: str, word: str) -> uuid.UUID:
    """The id of a pack word on an issue. It is the same before the word is stored, so the expert can tick a word
    the screen offers for an issue nobody has touched yet. Rows stored before the term model have other ids, so a
    stored row is paired with an offered word by topic and word, never by id."""
    return uuid.uuid5(issue_id, f"{topic_key}:{word.lower()}")


async def add_pack_terms(
    conn: AsyncConnection, case_id: uuid.UUID, issue_id: uuid.UUID, pack: MergedPack, wording: str
) -> int:
    """Insert the pack's words for the issue's wording as suggested words: unticked, for the expert to tick. One row
    for each topic and word, so this can be repeated after the wording changes. A row already there keeps the state
    it is in; one an earlier reword took away is offered again, unticked. A word the issue already has as the
    expert's or the model's own is not added beside it."""
    rows = [
        (
            pack_term_id(issue_id, topic, term["text"]),
            case_id,
            issue_id,
            term["text"],
            topic,
            term["auto"],
            term["strength"],
            Jsonb(term["strength_conditions"]),
            Jsonb(term["guards"]),
            issue_id,
            term["text"],
        )
        for topic, term in pack_term_rows(pack, wording)
    ]
    if not rows:
        return 0  # sending no rows would still cost a turn
    # One network turn, and still one statement a word: the screen lists words by the time each was stored
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.focus_terms (id, case_id, issue_id, term, origin, pack_topic_key, auto, strength,"
            " strength_conditions, guards, created_at)"
            " select %s, %s, %s, %s, 'pack', %s, %s, %s, %s, %s, clock_timestamp()"
            " where not exists (select 1 from app.focus_terms where issue_id = %s and pack_topic_key is null"
            " and lower(term) = lower(%s))"
            " on conflict (issue_id, coalesce(pack_topic_key, ''), lower(term)) do nothing",
            rows,
        )
        return cur.rowcount


async def retire_pack_terms(
    conn: AsyncConnection, issue_id: uuid.UUID, pack: MergedPack, wording: str
) -> dict[str, str | None]:
    """After an issue is reworded: the pack's rows for a topic and word the new wording does not bring in go back to
    unticked (removed, and marked `retired` so rewording back can tell them from words the expert unticked), so
    confirming does not search for them. Words the expert or the model added, and a row the new
    wording still brings in, stay as they were. Words belong to one issue, so no other issue is touched.
    Returns each word (in lower case) that was ticked on a row taken away, with how it was chosen: see `keep_ticks`."""
    rows = pack_term_rows(pack, wording)
    cur = await conn.execute(
        "with gone as (select id, lower(term) as word, status, chosen from app.focus_terms where issue_id = %s"
        " and origin = 'pack' and status in ('suggested', 'accepted') and (pack_topic_key, lower(term)) not in"
        " (select * from unnest(%s::text[], %s::text[])) for update)"
        " update app.focus_terms t set status = 'removed', retired = true from gone where t.id = gone.id"
        " returning gone.word, gone.status, gone.chosen",
        (issue_id, [topic for topic, _ in rows], [term["text"].lower() for _, term in rows]),
    )
    return {word: chosen for word, status, chosen in await cur.fetchall() if status == "accepted"}


async def keep_ticks(
    conn: AsyncConnection, issue_id: uuid.UUID, pack: MergedPack, wording: str, words: dict[str, str | None]
) -> list[uuid.UUID]:
    """A word the expert ticked under a topic the new wording left, and that another topic still brings in, stays
    ticked on that topic's rows, so a reword never stops a search the wording still asks for. Returns those rows."""
    left = [(topic, word) for topic, term in pack_term_rows(pack, wording) if (word := term["text"].lower()) in words]
    if not left:
        return []
    cur = await conn.execute(
        "update app.focus_terms t set status = 'accepted', chosen = k.chosen, retired = false"
        " from unnest(%s::text[], %s::text[], %s::text[]) as k (topic, word, chosen) where t.issue_id = %s"
        " and t.pack_topic_key = k.topic and lower(t.term) = k.word and t.status <> 'accepted' returning t.id",
        ([topic for topic, _ in left], [word for _, word in left], [words[word] for _, word in left], issue_id),
    )
    return [row[0] for row in await cur.fetchall()]


def same_words(wordings: Iterable[str | None], other: Iterable[str | None]) -> bool:
    """Whether any wording on one side is a wording on the other: same words, whatever the case and spacing."""
    mine = {" ".join(w.split()).casefold() for w in wordings if w}
    return bool(mine & {" ".join(w.split()).casefold() for w in other if w})


def stands_for(
    wordings: Iterable[str | None], word_ids: Iterable[str], other: Iterable[str | None], other_ids: Iterable[str]
) -> bool:
    """Whether one issue or question already stands for a candidate: the same words after squashing, or every letter
    word of the candidate is among the other's (it adds nothing). A candidate that only shares some words, or reaches
    beyond the other, is not stood for: it is its own, and the expert decides."""
    mine, theirs = set(word_ids), set(other_ids)
    return same_words(wordings, other) or (bool(mine) and mine <= theirs)


async def issue_standing_for(
    conn: AsyncConnection, case_id: uuid.UUID, wordings: Iterable[str | None], word_ids: list[str]
) -> uuid.UUID | None:
    """The issue already on the case that stands for these words (see `stands_for`); removed ones count too, so an
    issue the expert removed stays removed, but only for the same words or a span inside it. None when there is none."""
    cur = await conn.execute(
        "select id, text_verbatim, confirmed_text, source_word_ids from app.focus_issues where case_id = %s"
        " order by number",
        (case_id,),
    )
    wordings = list(wordings)
    for issue_id, text, confirmed, ids in await cur.fetchall():
        if stands_for(wordings, word_ids, (text, confirmed), ids or []):
            return uuid.UUID(str(issue_id))
    return None


async def seeded_issue(conn: AsyncConnection, question_id: uuid.UUID) -> tuple[uuid.UUID, datetime] | None:
    """The issue a question gave or was tied to, with when the question was added (read before it is removed)."""
    cur = await conn.execute(
        "select seeded_issue_id, created_at from app.questions where id = %s and seeded_issue_id is not null",
        (question_id,),
    )
    row = await cur.fetchone()
    return (row[0], row[1]) if row else None


async def withdraw_issue_of_removed_question(
    conn: AsyncConnection, case_id: uuid.UUID, issue_id: uuid.UUID, asked_at: datetime
) -> None:
    """Take out the expert-worded issue a removed question gave. An issue from the letter, one that was there before
    the question, or one another question stands on is kept; a removed issue can still be brought back."""
    cur = await conn.execute(
        "update app.focus_issues set status = 'removed' where id = %s and case_id = %s and origin = 'expert'"
        " and status <> 'removed' and created_at >= %s"
        " and not exists (select 1 from app.questions q where q.seeded_issue_id = app.focus_issues.id) returning id",
        (issue_id, case_id, asked_at),
    )
    if await cur.fetchone():
        await audit.record(conn, action="focus.issue_changed", target=f"focus_issue:{issue_id}", case_id=case_id)


async def seed_issues_from_questions(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack) -> int:
    """Each confirmed or edited question that has not given an issue yet gives one, or is tied to the issue that
    already stands for its words (the letter pass found it, or the expert removed it). Only while focused review is
    on for the case; returns how many issues were made. No model is asked and nothing is rewritten (rules 1, 2):

    - A question in the letter's own words gives a suggested issue with the question's text and letter word ids.
    - A question the expert reworded, or added by hand, has no letter span: it gives the expert's own wording as an
      issue of origin `expert`, which the table starts confirmed, with the pack's words as for any issue the expert
      types.

    Nothing is deleted when a question changes later. No wording is logged (rule 6)."""
    if not await on_for_case(conn, case_id):
        return 0
    cur = await conn.execute(
        "select id, text_verbatim, confirmed_text, source_word_ids from app.questions"
        " where case_id = %s and status in ('confirmed', 'edited') and seeded_issue_id is null order by number",
        (case_id,),
    )
    waiting = await cur.fetchall()
    if not waiting:
        return 0
    await lock_numbering(conn, case_id)
    made = 0
    for question_id, text, confirmed, ids in waiting:
        ids = list(ids or [])
        issue_id = await issue_standing_for(conn, case_id, (text, confirmed), ids)
        if issue_id is None:
            own = confirmed is not None or not ids  # reworded or added by hand: no letter span to cite
            wording = confirmed if confirmed is not None else text
            cur = await conn.execute(
                "insert into app.focus_issues (case_id, number, text_verbatim, source_word_ids, origin, status)"
                " values (%s, (select coalesce(max(number), 0) + 1 from app.focus_issues where case_id = %s),"
                " %s, %s, %s, %s) returning id",
                (
                    case_id,
                    case_id,
                    wording,
                    [] if own else ids,
                    "expert" if own else "letter",
                    "confirmed" if own else "suggested",
                ),
            )
            row = await cur.fetchone()
            assert row is not None
            issue_id = row[0]
            if own:
                await add_pack_terms(conn, case_id, issue_id, pack, wording)
            await audit.record(conn, action="focus.issue_changed", target=f"focus_issue:{issue_id}", case_id=case_id)
            made += 1
        await conn.execute("update app.questions set seeded_issue_id = %s where id = %s", (issue_id, question_id))
    return made
