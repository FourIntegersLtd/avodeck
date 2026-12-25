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

from psycopg import AsyncConnection

from app.core import audit
from app.core.contracts.focus import on_for_case
from app.core.packs import MergedPack

MAX_WORD_LENGTH = 60  # the longest search word kept
MAX_WORD_PARTS = 6  # a longer phrase is a sentence, not a search word
MAX_WORDS = 12  # the most words kept from one model answer
_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")
_PAGE = re.compile(r"^p(\d+)w")


def _squash(text: str) -> str:
    return " ".join(text.split())


def pack_terms(pack: MergedPack, wording: str) -> list[tuple[str, str]]:
    """(topic key, word) for every topic the wording triggers, in pack order. A word two topics share is listed
    once, under the first topic."""
    seen: set[str] = set()
    found: list[tuple[str, str]] = []
    for topic in pack.focus_topics_for(wording):
        for term in topic.get("terms", []):
            word = _squash(str(term))
            if word and word.lower() not in seen:
                seen.add(word.lower())
                found.append((str(topic["key"]), word))
    return found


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


def pack_term_id(issue_id: uuid.UUID, word: str) -> uuid.UUID:
    """The id of a pack word on an issue. It is the same before the word is stored, so the expert can tick a word
    the screen offers for an issue nobody has touched yet."""
    return uuid.uuid5(issue_id, word.lower())


async def add_pack_terms(
    conn: AsyncConnection, case_id: uuid.UUID, issue_id: uuid.UUID, pack: MergedPack, wording: str
) -> int:
    """Insert the pack's words for the issue's wording as suggested words: unticked, for the expert to tick. A word
    is never added twice to an issue (any case), so this can be repeated after the wording changes. A word already
    there keeps the state it is in; one an earlier reword took away is offered again, unticked."""
    rows = [(pack_term_id(issue_id, word), case_id, issue_id, word, topic) for topic, word in pack_terms(pack, wording)]
    if not rows:
        return 0  # sending no rows would still cost a turn
    # One network turn, and still one statement a word: the screen lists words by the time each was stored
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.focus_terms (id, case_id, issue_id, term, origin, pack_topic_key, created_at)"
            " values (%s, %s, %s, %s, 'pack', %s, clock_timestamp())"
            " on conflict (issue_id, lower(term)) do nothing",
            rows,
        )
        return cur.rowcount


async def retire_pack_terms(conn: AsyncConnection, issue_id: uuid.UUID, pack: MergedPack, wording: str) -> int:
    """After an issue is reworded: the pack's words that the new wording does not bring in go back to unticked
    (removed, and marked `retired` so rewording back can tell them from words the expert unticked), so
    confirming does not search for them. Words the expert or the model added, and a word the new
    wording still brings in, stay as they were. Words belong to one issue, so no other issue is touched."""
    keep = [word.lower() for _, word in pack_terms(pack, wording)]
    cur = await conn.execute(
        "update app.focus_terms set status = 'removed', retired = true where issue_id = %s and origin = 'pack'"
        " and status in ('suggested', 'accepted') and lower(term) <> all(%s::text[]) returning id",
        (issue_id, keep),
    )
    return len(await cur.fetchall())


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
