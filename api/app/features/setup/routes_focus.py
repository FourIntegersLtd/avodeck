"""Screen 06b: the issues in this case (decision 0039, flag `focus_filter`; architecture 5.2).

The issues in play are sentences of the letter of instruction (T-06b, run with the questions) and issues the
expert adds. Each carries the words to look for in the records: the pack's words for the topic its wording
triggers, words the expert adds and, for an issue the pack does not cover, words the model suggests (T-06c, flag
`focus_ai_terms`). A suggested word stays unticked until the expert ticks it; nothing else ticks one. "Confirm"
records a numbered focus version of the issues and ticked words and queues the scoring of the records against it.
Only the named expert changes anything here (`question.confirm`; no step-up, nothing risky happens). With the flag
off every route is 404.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterable
from datetime import date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import Depends, Query, Request, Response
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from app.core import audit, flags
from app.core.ai.kit import InvalidOutput
from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.case_identity import identity_for
from app.core.contracts.focus import (
    SCORE_FOCUS,
    CorePreview,
    case_focus,
    core_entries,
    core_preview,
    enabled_routes,
    frozen_settings,
    meaning_by_entry_on,
    queue_focus_scoring,
    require_focus_on,
    scoring_status,
    set_case_choice,
    version_settings,
)
from app.core.contracts.focus import unticked_for_you_count as _unticked_for_you
from app.core.contracts.record_entries import entries_status
from app.core.errors import ApiError, ProcessingPaused
from app.core.http import DbConn, IfMatch, etag, stale
from app.core.jobs import registry
from app.core.packs import MergedPack, default_library
from app.features.setup import ai_tasks, focus, services
from app.features.setup.common import not_found
from app.features.setup.identity import name_recorded
from app.features.setup.router import router
from app.features.setup.routes_case import Crypto, ViewContent, _case_packs, _pack, conflict
from app.features.setup.routes_questions import _issues_failed, _latest

FOCUS_AI = "focus_ai_terms"
Confirm = Annotated[CaseAccess, Depends(require_case_access("question.confirm"))]
# Focused review being on for the case (the staff flag AND the expert's choice, decision 0039) is checked after the
# person's access (a person without the role is told 403, not 404 about it).
On = Annotated[None, Depends(require_focus_on)]
AiOn = Annotated[None, Depends(flags.require_flag(FOCUS_AI))]


def _collapse(value: object) -> object:
    return " ".join(value.split()) if isinstance(value, str) else value


Wording = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]
Word = Annotated[str, BeforeValidator(_collapse), StringConstraints(min_length=1)]  # the longest is the route's to say


class IssueTermOut(BaseModel):
    id: uuid.UUID
    term: str
    origin: str = Field(description="Who put the word there: 'pack', 'ai' or 'expert'.")
    status: str
    topic_key: str | None = Field(default=None, description="The pack topic a pack word came from.")
    ticked: bool = Field(description="Whether the word will be used: the expert typed it or ticked it.")
    strength: str = Field(
        description="How much the word counts on its own, as its pack topic says; the pack's meaning."
    )
    auto: bool = Field(description="The pack marks the word as searched without a tick. Nothing acts on it yet.")
    enabled_by_expert: bool = Field(description="The expert typed or ticked the word.")
    version: int


class FocusIssueOut(BaseModel):
    id: uuid.UUID
    number: int
    text_verbatim: str
    confirmed_text: str | None
    origin: str = Field(description="'letter' (found in the letter), 'ai' or 'expert' (added by the expert).")
    status: str
    version: int
    page: int | None = Field(default=None, description="The first page of the letter the issue is on; none if added.")
    topic_covered: bool = Field(description="The pack has words for this issue's wording.")
    terms: list[IssueTermOut]


class FocusPeriodOut(BaseModel):
    """The days the expert reads in full, both included."""

    start: date
    end: date


class FocusOut(BaseModel):
    index_date: date | None = Field(
        description="The date of the event the case is about, as the expert gave it (none if not); it takes effect"
        " with the next confirm."
    )
    period: FocusPeriodOut | None = Field(
        description="The period the expert reads in full, as they set it (none if not); it takes effect with the next"
        " confirm."
    )
    issues: list[FocusIssueOut]
    version: int | None = Field(description="The newest confirmed focus version, or none.")
    reading: bool = Field(description="A letter is still being read, so issues may still appear.")
    issues_to_find: bool = Field(
        description="Issues were never looked for in a letter already read, or a question the expert confirmed has"
        " given none: `POST /focus/find-issues` does both. False while a letter is being read."
    )
    letter_failed: bool = Field(
        description="The last reading of a letter failed, so issues of it may be missing. `POST /questions/read-again`"
        " tries once more. False while one is being read."
    )
    ai_terms_available: bool = Field(description="The expert may ask for suggested words for an uncovered issue.")
    pending_changes: bool = Field(
        description="The expert has issues, words or dates that are not in the newest confirmed version (or there is"
        " none yet), and only a confirm puts them in force. False when only the packs or searches changed"
        " (`packs_updated`)."
    )
    packs_updated: bool = Field(
        description="The packs or the searches have changed since the newest confirmed version and the expert changed"
        " nothing: the records are still sorted by the earlier ones until they confirm again."
    )
    fingerprint: str = Field(
        description="Stands for what this answer shows: the issues, their words with each tick, the dates, and the"
        " packs and searches in force. Send it back as `seen` when confirming."
    )
    unticked_for_you: int = Field(
        description="Words of the issues in play (of every issue, once all are taken out of a confirmed case) that"
        " Avodeck itself had ticked and has unticked (migration 0384), and that are still unticked. Back to 0 once the"
        " expert confirms what they see; until then the records may still be sorted by them."
    )


class FocusConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seen: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] = Field(
        description="The `fingerprint` of the `GET /focus` the expert was shown."
    )
    without_words: StrictBool | None = Field(
        default=None,
        description="The expert was told which issues have no ticked word, so no word is looked for on them, and goes"
        " on. Without it such a confirm is refused: 409 `no_words`, with the numbers of those `issues`.",
    )


class FocusFoundOut(BaseModel):
    found: int = Field(description="How many issues the questions already confirmed gave now.")
    reading: bool = Field(description="A letter is being read for its issues, so more may appear.")


class FocusSuggestedOut(BaseModel):
    unavailable: bool = Field(description="The model could not answer just now; nothing was added.")
    issue: FocusIssueOut


class FocusConfirmedOut(BaseModel):
    version: int
    issues: int
    words: int
    changed: bool = Field(description="False when nothing differs from the last confirmed version.")
    scoring_queued: bool
    must_read_before: int | None = Field(
        default=None,
        description="How many entries had to be read in full until this confirm (pages set aside left out). None for a"
        " first confirm, one that changed nothing, or an earlier version with no must-read group.",
    )
    must_read_now: int | None = Field(
        default=None,
        description="How many entries must be read in full now, by the entries found so far; none when"
        " `must_read_before` is.",
    )


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iso_date(value: object) -> object:
    """A clear (null) or exactly `YYYY-MM-DD`; anything else is refused (never echoed back)."""
    if value is None:
        return None
    if isinstance(value, str) and _ISO_DATE.match(value):
        return date.fromisoformat(value)  # a ValueError (2025-02-30) is a 422
    raise ValueError("a date as YYYY-MM-DD, or null")


class IndexDateIn(BaseModel):
    """Sent in full: a date, or null to clear it (a body without the key is refused, so a clear is always said)."""

    model_config = ConfigDict(extra="forbid")

    index_date: Annotated[date | None, BeforeValidator(_iso_date)]


class IndexDateOut(BaseModel):
    index_date: date | None


class FocusPeriodIn(BaseModel):
    """Both days, both included."""

    model_config = ConfigDict(extra="forbid")

    start: Annotated[date, BeforeValidator(_iso_date)]
    end: Annotated[date, BeforeValidator(_iso_date)]


class CoreCountOut(CorePreview):
    """What the contract counts, as it is, and whether the count can still grow."""

    all_found: bool = Field(description="Every entry has been found. While false the count may still go up.")


class NewIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Wording


class IssueUpdate(BaseModel):
    """Exactly one change: accept the issue (also brings a removed one back), reword it, or remove it."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool | None = None
    text: Wording | None = None
    remove: bool | None = None

    @model_validator(mode="after")
    def _one(self) -> IssueUpdate:
        given = [self.confirm is True, self.text is not None, self.remove is True]
        if sum(given) != 1 or self.confirm is False or self.remove is False:
            raise ValueError("send one change")
        return self


class NewTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # said in the schema, checked by the route: its answer names the limit in plain words
    term: Word = Field(json_schema_extra={"maxLength": focus.MAX_WORD_LENGTH})


class TermUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticked: bool


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_id: uuid.UUID


_ISSUE = (
    "select id, number, text_verbatim, confirmed_text, origin, status, version, source_word_ids from app.focus_issues"
)
_TERM = (
    "select id, issue_id, term, origin, status, pack_topic_key, retired, version, strength, auto, enabled_by_expert"
    " from app.focus_terms"
)
# What a snapshot word copies from its row: the pack's, never the expert's.
_PACK_SAYS = ("strength", "auto", "guards", "strength_conditions")


def _term(row: dict[str, Any]) -> IssueTermOut:
    return IssueTermOut(
        id=row["id"],
        term=row["term"],
        origin=row["origin"],
        status=row["status"],
        topic_key=row["pack_topic_key"],
        ticked=row["status"] == "accepted",  # typed or ticked by the expert, never assumed
        strength=row["strength"],
        auto=row["auto"],
        enabled_by_expert=row["enabled_by_expert"],
        version=row["version"],
    )


def _with_offered(issue: dict[str, Any], stored: list[IssueTermOut], pack: MergedPack) -> list[IssueTermOut]:
    """The issue's words as shown: first those the pack has for its wording, in pack order (a word two topics share
    once for each), then the others as they were added. A pack word not stored yet (an issue of the letter nobody has
    touched) is offered unticked, so the expert sees every word before confirming. A word held as the expert's or the
    model's own is not offered beside itself."""
    if issue["status"] == "removed":
        return stored
    kept = {(t.topic_key, t.term.lower()): t for t in stored}
    offered = {
        (topic, term["text"].lower()): IssueTermOut(
            id=focus.pack_term_id(issue["id"], topic, term["text"]),
            term=term["text"],
            origin="pack",
            status="suggested",
            topic_key=topic,
            ticked=False,
            strength=term["strength"],
            auto=term["auto"],
            enabled_by_expert=False,
            version=1,
        )
        for topic, term in focus.pack_term_rows(pack, issue["confirmed_text"] or issue["text_verbatim"])
    }
    shown = [kept.get(key, term) for key, term in offered.items() if key in kept or (None, key[1]) not in kept]
    return shown + [t for k, t in kept.items() if k not in offered]


async def _store_offered(conn: DbConn, case_id: uuid.UUID, pack: MergedPack, term_id: uuid.UUID) -> None:
    """Store the pack words of the issue that offers this one, as suggested, so that it can be ticked. Nothing
    happens when it is stored already or no issue offers it."""
    for issue in await _issues(conn, case_id, pack):
        if issue.status != "removed" and any(t.id == term_id for t in issue.terms):
            await focus.add_pack_terms(conn, case_id, issue.id, pack, issue.confirmed_text or issue.text_verbatim)


async def _store_if_offered(
    conn: DbConn, case_id: uuid.UUID, issue_id: uuid.UUID, pack: MergedPack, wording: str, word: str
) -> None:
    """A typed word the issue's topics offer is their word: store their rows, so that those are what is ticked."""
    if any(term["text"].lower() == word.lower() for _, term in focus.pack_term_rows(pack, wording)):
        await focus.add_pack_terms(conn, case_id, issue_id, pack, wording)


async def _issues(conn: DbConn, case_id: uuid.UUID, pack: Any, only: uuid.UUID | None = None) -> list[FocusIssueOut]:
    only_sql, args = (" and id = %s", (case_id, only)) if only else ("", (case_id,))
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{_ISSUE} where case_id = %s{only_sql} order by number, id", args)  # noqa: S608
        issues = await cur.fetchall()
        await cur.execute(f"{_TERM} where case_id = %s order by created_at, id", (case_id,))  # noqa: S608
        terms = await cur.fetchall()
    by_issue: dict[uuid.UUID, list[IssueTermOut]] = {}
    for row in terms:
        by_issue.setdefault(row["issue_id"], []).append(_term(row))
    return [
        FocusIssueOut(
            id=i["id"],
            number=i["number"],
            text_verbatim=i["text_verbatim"],
            confirmed_text=i["confirmed_text"],
            origin=i["origin"],
            status=i["status"],
            version=i["version"],
            page=focus.page_of(i["source_word_ids"] or []) if i["origin"] != "expert" else None,
            topic_covered=bool(pack.focus_topics_for(i["confirmed_text"] or i["text_verbatim"])),
            terms=_with_offered(i, by_issue.get(i["id"], []), pack),
        )
        for i in issues
    ]


async def _shown(
    conn: DbConn, case_id: uuid.UUID, pack: MergedPack
) -> tuple[list[FocusIssueOut], FocusPeriodOut | None, date | None, dict[str, Any]]:
    """What the screen shows and a confirm attests to, and last what a version freezes of ours (`_OURS`), which decides
    the count shown beside it; `_fingerprint` is taken of it all."""
    # no part of ours depends on the dates, and there may be none yet
    routes, meaning = await enabled_routes(conn, case_id), await meaning_by_entry_on(conn, case_id)
    frozen = frozen_settings(pack, date.min, date.min, routes=routes, meaning_by_entry=meaning)
    return (
        await _issues(conn, case_id, pack),
        await _period(conn, case_id),
        await _index_date(conn, case_id),
        {k: v for k, v in frozen.items() if k in _OURS},
    )


def _words_shown(issue: FocusIssueOut, adding: Iterable[str]) -> list[tuple[str, str, bool]]:
    """(topic, word, ticked) for each row shown, with each of `adding` ticked on every row that has it."""
    rows = {(t.term.lower(), t.topic_key or ""): t.ticked for t in issue.terms}
    for word in adding:
        for key in [k for k in rows if k[0] == word] or [(word, "")]:
            rows[key] = True
    return sorted((word, topic, ticked) for (word, topic), ticked in rows.items())


def _fingerprint(
    issues: list[FocusIssueOut],
    period: FocusPeriodOut | None,
    index_date: date | None,
    ours: dict[str, Any],
    adding: Iterable[str] = (),
) -> str:
    """One value for everything on the screen that a confirm attests to: each issue with its wording, whether it is
    taken out, and its words with their ticks; the period and the date of the event; the packs, rules and searches in
    force. What only the store knows (a version number, whether an offered word is stored yet, the capitals a word was
    typed in) is left out. With `adding` (words in lower case) it is what the same screen gives once those are ticked
    on every issue not taken out."""
    more = tuple(adding)
    shown = {
        "issues": [
            [
                str(i.id),
                i.status == "removed",
                i.confirmed_text or i.text_verbatim,
                _words_shown(i, () if i.status == "removed" else more),
            ]
            for i in issues
        ],
        "period": [period.start.isoformat(), period.end.isoformat()] if period else None,
        "index_date": index_date.isoformat() if index_date else None,
        "ours": ours,
    }
    return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()


async def _issue_row(conn: DbConn, case_id: uuid.UUID, issue_id: uuid.UUID) -> dict[str, Any]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{_ISSUE} where id = %s and case_id = %s", (issue_id, case_id))  # noqa: S608
        row = await cur.fetchone()
    if row is None:
        raise not_found()
    return row


async def _one(conn: DbConn, case_id: uuid.UUID, pack: Any, issue_id: uuid.UUID) -> FocusIssueOut:
    return (await _issues(conn, case_id, pack, issue_id))[0]


async def _term_row(conn: DbConn, case_id: uuid.UUID, term_id: uuid.UUID) -> dict[str, Any]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{_TERM} where id = %s and case_id = %s", (term_id, case_id))  # noqa: S608
        row = await cur.fetchone()
    if row is None:
        raise not_found()
    return row


async def _last_version(conn: DbConn, case_id: uuid.UUID) -> dict[str, Any] | None:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select version, snapshot from app.focus_versions where case_id = %s order by version desc limit 1",
            (case_id,),
        )
        return await cur.fetchone()


def _same(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Whether `new` says what the stored version `old` says. A version confirmed before words carried their origin,
    how they were chosen, or what the pack says of them, has none on its words; that alone is no difference (the
    expert changed nothing).
    A pack that has moved on since is not the expert's change either, so it is told apart (`_packs_moved_on`): it waits
    for a confirm all the same."""
    if len(old["terms"]) != len(new["terms"]):
        return False
    terms = [
        {k: v for k, v in n.items() if k in o or k not in ("origin", "chosen", *_PACK_SAYS)}
        for o, n in zip(old["terms"], new["terms"], strict=True)
    ]
    ours, theirs = {**old, "pack_versions": None}, {**new, "terms": terms, "pack_versions": None}
    return ours == theirs


# What a version freezes that is Avodeck's to change, never the expert's: a release or a flag moves these.
_OURS = ("pack_versions", "rule_set", "routes", "meaning_by_entry")


def _same_from_expert(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Whether the expert changed nothing since `old`: the issues, words and dates are its own. The topic the packs
    file a word under is not theirs (R10-16)."""

    def theirs(snapshot: dict[str, Any]) -> dict[str, Any]:
        terms = [
            {**{k: v for k, v in t.items() if k not in _PACK_SAYS}, "pack_topic_key": None} for t in snapshot["terms"]
        ]
        return {**{k: v for k, v in snapshot.items() if k not in _OURS}, "terms": terms}

    return _same(theirs(old), theirs(new))


def _packs_moved_on(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Whether `old` was confirmed under other packs than `new`. They decide what is always read in full, so the group
    `old` was sorted into may not be the one the expert was just shown a count of (FR-17). A version from before pack
    versions were kept says nothing about it."""
    return old.get("pack_versions") is not None and old["pack_versions"] != new["pack_versions"]


async def _index_date(conn: DbConn, case_id: uuid.UUID) -> date | None:
    cur = await conn.execute("select index_date from app.focus_settings where case_id = %s", (case_id,))
    row = await cur.fetchone()
    return row[0] if row else None


async def _period(conn: DbConn, case_id: uuid.UUID) -> FocusPeriodOut | None:
    cur = await conn.execute(
        "select period_start, period_end from app.focus_settings"
        " where case_id = %s and period_start is not null and period_end is not null",
        (case_id,),
    )
    row = await cur.fetchone()
    return FocusPeriodOut(start=row[0], end=row[1]) if row else None


async def _refuse_unusable(request: Request, conn: DbConn, case_id: uuid.UUID, period: FocusPeriodIn) -> None:
    if period.start > period.end:
        raise ApiError("invalid", "The period cannot end before it starts.", 422)
    _refuse_future(await _pack(request, conn, case_id), period.end)


def _refuse_future(pack: Any, day: date) -> None:
    if day > datetime.now(ZoneInfo(pack.timezone)).date():
        raise ApiError("invalid", "The date cannot be in the future.", 422)


async def _snapshot(conn: DbConn, case_id: uuid.UUID, pack: MergedPack) -> dict[str, Any]:
    """What a version records: the issues not removed and the words the expert typed or ticked, in number order.
    Each word says which (`chosen`); a suggested word nobody ticked is not in it."""
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select id, number, coalesce(confirmed_text, text_verbatim) as text from app.focus_issues"
            " where case_id = %s and status <> 'removed' order by number",
            (case_id,),
        )
        issues = await cur.fetchall()
        await cur.execute(
            "select t.id, t.issue_id, t.term, t.origin, t.pack_topic_key, t.chosen, t.strength, t.auto, t.guards,"
            " t.strength_conditions from app.focus_terms t"
            " join app.focus_issues i on i.id = t.issue_id"
            " where t.case_id = %s and i.status <> 'removed' and t.status = 'accepted'"
            " order by i.number, t.created_at, t.id",
            (case_id,),
        )
        rows = await cur.fetchall()
    # Each word once for each issue: of its ticked rows, the one first in pack order. The version names the topic the
    # issue's wording brings the word in under now, with what that topic says of it.
    order: dict[uuid.UUID, dict[tuple[str | None, str], int]] = {}
    now: dict[uuid.UUID, dict[str, tuple[str, dict[str, Any]]]] = {}
    for i in issues:
        offered = focus.pack_term_rows(pack, i["text"])
        order[i["id"]] = {(topic, term["text"].lower()): n for n, (topic, term) in enumerate(offered)}
        now[i["id"]] = {}
        for topic, term in offered:
            now[i["id"]].setdefault(term["text"].lower(), (topic, term))
    words: dict[tuple[uuid.UUID, str], list[dict[str, Any]]] = {}
    for row in rows:
        words.setdefault((row["issue_id"], row["term"].lower()), []).append(row)
    kept = []
    for (issue_id, word), found in words.items():
        at = order[issue_id]
        t = min(found, key=lambda r: at.get((r["pack_topic_key"], word), len(at)))
        topic, says = t["pack_topic_key"], t
        if topic and (topic, word) not in at:
            topic, says = now[issue_id].get(word, (topic, t))
        kept.append(
            {
                "id": str(t["id"]),
                "issue_id": str(issue_id),
                "term": t["term"],
                "pack_topic_key": topic,
                "origin": t["origin"],
                # none stored for a word chosen before that was kept: then where it came from says it
                "chosen": t["chosen"] or ("typed" if t["origin"] == "expert" else "ticked"),
                **{k: says[k] for k in _PACK_SAYS},
            }
        )
    snapshot: dict[str, Any] = {
        "issues": [{"id": str(i["id"]), "number": i["number"], "text": i["text"]} for i in issues],
        "terms": kept,
    }
    index_date = await _index_date(conn, case_id)
    if index_date is not None:  # left out when there is none, so a case without one equals its older versions
        snapshot["index_date"] = index_date.isoformat()
    period = await _period(conn, case_id)
    if period is not None:  # left out when there is none: such a version is read through its index date
        snapshot |= frozen_settings(
            pack,
            period.start,
            period.end,
            routes=await enabled_routes(conn, case_id),
            meaning_by_entry=await meaning_by_entry_on(conn, case_id),
        )
    return snapshot


class FocusChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool = Field(description="Focus on the issues in this case: true to switch on, false to switch off.")


class FocusChoiceOut(BaseModel):
    available: bool = Field(description="The staff flag is on for the case's named expert, so the switch is shown.")
    case_choice: bool | None = Field(description="The choice saved on this case.")
    account_default: bool = Field(description="What the expert's next new case will start with.")
    on: bool = Field(description="Focused review is on for this case: the flag AND the choice.")
    set_by: uuid.UUID | None
    set_at: datetime | None


async def _issues_awaited(conn: DbConn, case_id: uuid.UUID) -> bool:
    """A letter was read for its questions but its issues were never asked (read while focused review was off)."""
    cur = await conn.execute("select app.setup_issues_awaited(%s)", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def _queue_awaited_issues(conn: DbConn, case_id: uuid.UUID) -> None:
    """Switched on: queue the reading job so it asks for the issues of letters already read. One job waits per case:
    a job still queued reads the flag and the choice when it starts, so a second switch reuses it (the row is locked
    until this request commits, so a worker's claim waits and then sees the choice). A running job may have decided
    before the switch, so it does not count."""
    if not await _issues_awaited(conn, case_id):
        return
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"extract_questions:{case_id}",))
    cur = await conn.execute("select app.lock_queued_job(%s, %s)", (case_id, "extract_questions"))
    waiting = await cur.fetchone()
    if waiting is None or waiting[0] is None:
        await registry.enqueue(conn, case_id, "extract_questions")


async def _reading_issues(conn: DbConn, case_id: uuid.UUID) -> bool:
    """The issues of a letter already read are being asked for: some are awaited and a reading job is under way."""
    if not await _issues_awaited(conn, case_id):
        return False
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = 'extract_questions'"
        " and status in ('queued', 'running', 'paused'))",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def _find_issues(conn: DbConn, case_id: uuid.UUID, pack: MergedPack) -> int:
    """Questions confirmed while focused review was off give their issues now; the letter pass still owed is queued
    after, so it finds them already there. Returns how many issues the questions gave. Safe to repeat."""
    made = await focus.seed_issues_from_questions(conn, case_id, pack)
    await _queue_awaited_issues(conn, case_id)
    return made


async def _issues_to_find(conn: DbConn, case_id: uuid.UUID, latest: dict[str, Any] | None) -> bool:
    """`_find_issues` has something to do and nothing is doing it: focused review can be on in a case without the
    case's own switch having been pressed, which is what runs it (WRONG-009). Not after a letter pass that failed:
    "What you've been asked" says so and offers to read the letter again."""
    cur = await conn.execute(
        "select exists (select 1 from app.questions where case_id = %s and status in ('confirmed', 'edited')"
        " and seeded_issue_id is null)",
        (case_id,),
    )
    row = await cur.fetchone()
    if row and row[0]:
        return True
    return await _issues_awaited(conn, case_id) and not await _issues_failed(conn, case_id, latest)


async def _scoring_wanted(conn: DbConn, case_id: uuid.UUID) -> bool:
    """A confirmed focus version exists and no scoring job is waiting, running or paused for the case."""
    if await scoring_status(conn, case_id) == "none":
        return False
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = %s"
        " and status in ('queued', 'running', 'paused'))",
        (case_id, SCORE_FOCUS),
    )
    row = await cur.fetchone()
    return not bool(row and row[0])


@router.put("/cases/{case_id}/focus-choice", response_model=FocusChoiceOut)
async def put_focus_choice(
    case_id: uuid.UUID, body: FocusChoiceIn, access: Confirm, request: Request, conn: DbConn
) -> FocusChoiceOut:
    """The named expert's choice of focused review for this case (decision 0039, amended). 404 while the staff flag is
    off for them. Switching on queues the issues of letters already read; switching off deletes nothing. No step-up."""
    if not (await case_focus(conn, case_id)).flag_on:
        raise not_found()
    # whether this is a real change from off to on is read from the stored choice under a lock held to the end of the
    # request, so two simultaneous PUTs cannot both see "off"
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"focus_choice:{case_id}",))
    was_on = (await case_focus(conn, case_id)).on
    found = await set_case_choice(conn, case_id, body.enabled)
    if found is None:
        raise not_found()
    await audit.record(conn, action="focus.choice_changed", target=f"focus_choice:{case_id}", case_id=case_id)
    if found.on:
        await _find_issues(conn, case_id, await _pack(request, conn, case_id))
        # records read while it was off were not scored (the bundle-finish hook is skipped while off) though the status
        # may still read ready; scores are rewritten when an entry is scored again, so a confirmed version is scored
        # in full now, unless that job is already waiting or running
        if not was_on and await _scoring_wanted(conn, case_id):
            await queue_focus_scoring(conn, case_id)
    return FocusChoiceOut(
        available=found.flag_on,
        case_choice=found.case_choice,
        account_default=found.account_default,
        on=found.on,
        set_by=found.set_by,
        set_at=found.set_at,
    )


@router.get("/cases/{case_id}/focus", response_model=FocusOut)
async def get_focus(case_id: uuid.UUID, access: ViewContent, _on: On, request: Request, conn: DbConn) -> FocusOut:
    pack = await _pack(request, conn, case_id)
    latest = await _latest(conn, case_id)
    last = await _last_version(conn, case_id)
    unread = bool(latest and latest["unread"])
    held = bool(latest and (latest["failed"] or latest["blocked"]))
    # nothing reads a letter before the person it is about is named: "What you've been asked" says so
    reading = (unread and not held and await name_recorded(conn, case_id)) or await _reading_issues(conn, case_id)
    snapshot = await _snapshot(conn, case_id, pack)
    shown = await _shown(conn, case_id, pack)
    issues, period, index_date, _ = shown
    before = last["snapshot"] if last else None
    recorded = before is not None or bool(snapshot["issues"])  # else a confirm would have nothing to record
    unchanged = before is not None and _same_from_expert(before, snapshot)  # by the expert
    ours_moved = before is not None and (not _same(before, snapshot) or _packs_moved_on(before, snapshot))
    return FocusOut(
        index_date=index_date,
        period=period,
        issues=issues,
        version=int(last["version"]) if last else None,
        reading=reading,
        issues_to_find=not reading and await _issues_to_find(conn, case_id, latest),
        letter_failed=not reading
        and (bool(latest and latest["unread"] and latest["failed"]) or await _issues_failed(conn, case_id, latest)),
        ai_terms_available=await flags.is_enabled(conn, FOCUS_AI),
        pending_changes=recorded and not unchanged,
        packs_updated=unchanged and ours_moved,
        fingerprint=_fingerprint(*shown),
        # with every issue taken out, theirs still wait in the version in force for the next confirm
        unticked_for_you=await _unticked_for_you(
            conn, case_id, include_removed_issues=before is not None and not snapshot["issues"]
        ),
    )


@router.post("/cases/{case_id}/focus/find-issues", response_model=FocusFoundOut)
async def find_issues(case_id: uuid.UUID, access: Confirm, _on: On, request: Request, conn: DbConn) -> FocusFoundOut:
    """Look for the issues that were never looked for (`FocusOut.issues_to_find`): what the case's own switch does when
    it is pressed, for a case where focused review is on and nobody pressed it. The switch itself is not touched."""
    found = await _find_issues(conn, case_id, await _pack(request, conn, case_id))
    await audit.record(conn, action="focus.issues_looked_for", target=f"case:{case_id}", case_id=case_id)
    return FocusFoundOut(found=found, reading=await _reading_issues(conn, case_id))


@router.put("/cases/{case_id}/focus/index-date", response_model=IndexDateOut)
async def set_index_date(
    case_id: uuid.UUID, body: IndexDateIn, access: Confirm, _on: On, request: Request, conn: DbConn
) -> IndexDateOut:
    """Give, change or clear the date of the event the case is about. It waits for the next confirm, like a word."""
    pack = await _pack(request, conn, case_id)
    if body.index_date is not None:
        _refuse_future(pack, body.index_date)
    await conn.execute(
        "insert into app.focus_settings (case_id, index_date) values (%s, %s)"
        " on conflict (case_id) do update set index_date = excluded.index_date",
        (case_id, body.index_date),
    )
    await audit.record(conn, action="focus.index_date_changed", target=f"focus_settings:{case_id}", case_id=case_id)
    return IndexDateOut(index_date=body.index_date)


@router.put("/cases/{case_id}/focus/period", response_model=FocusPeriodOut)
async def set_period(
    case_id: uuid.UUID, body: FocusPeriodIn, access: Confirm, _on: On, request: Request, conn: DbConn
) -> FocusPeriodOut:
    """Set or change the period the expert reads in full (decision 0048). It waits for the next confirm, like a word."""
    await _refuse_unusable(request, conn, case_id, body)
    await conn.execute(
        "insert into app.focus_settings (case_id, period_start, period_end) values (%s, %s, %s)"
        " on conflict (case_id) do update set period_start = excluded.period_start, period_end = excluded.period_end",
        (case_id, body.start, body.end),
    )
    await audit.record(conn, action="focus.period_changed", target=f"focus_settings:{case_id}", case_id=case_id)
    return FocusPeriodOut(start=body.start, end=body.end)


@router.get("/cases/{case_id}/focus/core-count", response_model=CoreCountOut)
async def count_core(
    case_id: uuid.UUID,
    period: Annotated[FocusPeriodIn, Query()],
    access: ViewContent,
    _on: On,
    request: Request,
    conn: DbConn,
) -> CoreCountOut:
    """How many entries this period would mean reading in full, before it is confirmed (FR-17). Saves nothing."""
    await _refuse_unusable(request, conn, case_id, period)
    counted = await core_preview(conn, case_id, period.start, period.end)
    if counted is None:
        raise not_found()
    return CoreCountOut(**counted.model_dump(), all_found=await entries_status(conn, case_id) == "ready")


@router.post("/cases/{case_id}/focus/issues", response_model=FocusIssueOut, status_code=201)
async def add_issue(
    case_id: uuid.UUID, body: NewIssue, access: Confirm, _on: On, request: Request, response: Response, conn: DbConn
) -> FocusIssueOut:
    pack = await _pack(request, conn, case_id)
    await focus.lock_numbering(conn, case_id)
    cur = await conn.execute(
        "insert into app.focus_issues (case_id, number, text_verbatim, source_word_ids, origin, status)"
        " values (%s, (select coalesce(max(number), 0) + 1 from app.focus_issues where case_id = %s), %s, '{}',"
        " 'expert', 'confirmed') returning id",
        (case_id, case_id, body.text),
    )
    row = await cur.fetchone()
    assert row is not None
    await focus.add_pack_terms(conn, case_id, row[0], pack, body.text)
    await audit.record(conn, action="focus.issue_changed", target=f"focus_issue:{row[0]}", case_id=case_id)
    out = await _one(conn, case_id, pack, row[0])
    response.headers["etag"] = etag(out.version)
    return out


@router.patch("/cases/{case_id}/focus/issues/{issue_id}", response_model=FocusIssueOut)
async def update_issue(
    case_id: uuid.UUID,
    issue_id: uuid.UUID,
    body: IssueUpdate,
    access: Confirm,
    _on: On,
    if_match: IfMatch,
    request: Request,
    response: Response,
    conn: DbConn,
) -> FocusIssueOut:
    row = await _issue_row(conn, case_id, issue_id)
    if row["version"] != if_match:
        raise stale()
    if body.text is None and not body.remove and row["status"] == "edited":
        # already in play: the guard has no edited -> confirmed step, and there is nothing to record
        out = await _one(conn, case_id, await _pack(request, conn, case_id), issue_id)
        response.headers["etag"] = etag(out.version)
        return out
    args: tuple[str, ...] = ()
    if body.text is not None:
        sql, args = "confirmed_text = %s, status = 'edited'", (body.text,)
    elif body.remove:
        sql = "status = 'removed'"
    else:
        sql = "status = 'confirmed'"
    cur = await conn.execute(
        f"update app.focus_issues set {sql} where id = %s and version = %s returning id",  # noqa: S608
        (*args, issue_id, if_match),
    )
    if await cur.fetchone() is None:
        raise stale()
    pack = await _pack(request, conn, case_id)
    if body.remove is not True:
        wording = body.text or row["confirmed_text"] or row["text_verbatim"]
        gone: dict[str, str | None] = {}
        if body.text is not None:
            gone = await focus.retire_pack_terms(conn, issue_id, pack, wording)  # the old wording's words go
        # the issue is now the expert's to use: the pack's words for its wording come with it (none are added twice)
        await focus.add_pack_terms(conn, case_id, issue_id, pack, wording)
        for term_id in await focus.keep_ticks(conn, issue_id, pack, wording, gone):
            await audit.record(conn, action="focus.term_changed", target=f"focus_term:{term_id}", case_id=case_id)
    await audit.record(conn, action="focus.issue_changed", target=f"focus_issue:{issue_id}", case_id=case_id)
    out = await _one(conn, case_id, pack, issue_id)
    response.headers["etag"] = etag(out.version)
    return out


@router.post("/cases/{case_id}/focus/issues/{issue_id}/terms", response_model=IssueTermOut, status_code=201)
async def add_term(
    case_id: uuid.UUID,
    issue_id: uuid.UUID,
    body: NewTerm,
    access: Confirm,
    _on: On,
    request: Request,
    response: Response,
    conn: DbConn,
) -> IssueTermOut:
    issue = await _issue_row(conn, case_id, issue_id)
    if len(body.term) > focus.MAX_WORD_LENGTH:
        longest = focus.MAX_WORD_LENGTH
        raise ApiError("word_too_long", f"Please keep it to {longest} characters or fewer.", 422, longest=longest)
    if issue["status"] == "removed":
        raise conflict("This issue has been removed.")
    pack = await _pack(request, conn, case_id)
    await _store_if_offered(conn, case_id, issue_id, pack, issue["confirmed_text"] or issue["text_verbatim"], body.term)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            f"{_TERM} where issue_id = %s and lower(term) = lower(%s) order by created_at, id",  # noqa: S608
            (issue_id, body.term),
        )
        existing = await cur.fetchall()
    if not existing:
        cur2 = await conn.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin, status, chosen, created_at)"
            " values (%s, %s, %s, 'expert', 'accepted', 'typed', clock_timestamp()) returning id",
            (case_id, issue_id, body.term),
        )
        new = await cur2.fetchone()
        assert new is not None
        ticked = [new[0]]
    else:  # every topic's row of the word: unticked by the expert, or suggested and never ticked
        ticked = [row["id"] for row in existing if not _term(row).ticked]
        if not ticked:
            raise conflict("This word is already there.")
        await conn.execute(
            "update app.focus_terms set status = 'accepted', chosen = 'typed', retired = false where id = any(%s)",
            (ticked,),
        )
    for term_id in ticked:
        await audit.record(conn, action="focus.term_changed", target=f"focus_term:{term_id}", case_id=case_id)
    term_id = ticked[0]
    out = _term(await _term_row(conn, case_id, term_id))
    response.headers["etag"] = etag(out.version)
    return out


@router.patch("/cases/{case_id}/focus/terms/{term_id}", response_model=IssueTermOut)
async def tick_term(
    case_id: uuid.UUID,
    term_id: uuid.UUID,
    body: TermUpdate,
    access: Confirm,
    _on: On,
    if_match: IfMatch,
    request: Request,
    response: Response,
    conn: DbConn,
) -> IssueTermOut:
    await _store_offered(conn, case_id, await _pack(request, conn, case_id), term_id)
    row = await _term_row(conn, case_id, term_id)
    if row["version"] != if_match:
        raise stale()
    if _term(row).ticked != body.ticked or row["retired"]:  # a tick or untick is the expert's own choice
        # a word of their own is one they typed, however often they untick it and tick it again
        chosen = None if not body.ticked else "typed" if row["origin"] == "expert" else "ticked"
        cur = await conn.execute(
            "update app.focus_terms set status = %s, chosen = %s, retired = false"
            " where id = %s and version = %s returning id",
            ("accepted" if body.ticked else "removed", chosen, term_id, if_match),
        )
        if await cur.fetchone() is None:
            raise stale()
        await audit.record(conn, action="focus.term_changed", target=f"focus_term:{term_id}", case_id=case_id)
        row = await _term_row(conn, case_id, term_id)
    out = _term(row)
    response.headers["etag"] = etag(out.version)
    return out


@router.post("/cases/{case_id}/focus/suggest-terms", response_model=FocusSuggestedOut)
async def suggest_terms(
    case_id: uuid.UUID,
    body: SuggestRequest,
    access: Confirm,
    _on: On,
    _ai: AiOn,
    request: Request,
    crypto: Crypto,
    conn: DbConn,
) -> FocusSuggestedOut:
    """T-06c runs here, not as a job: it reads one issue's wording (no records) and answers in seconds. When the
    model cannot answer the expert is told and adds words by hand; nothing is added."""
    issue = await _issue_row(conn, case_id, body.issue_id)
    if issue["status"] == "removed":
        raise conflict("This issue has been removed.")
    pack = await _pack(request, conn, case_id)
    wording = issue["confirmed_text"] or issue["text_verbatim"]
    if pack.focus_topics_for(wording):
        raise ApiError("topic_covered", "The pack already has words for this issue.", 409)
    kit = services.current().kit
    unavailable = kit is None
    if kit is not None:
        who = await identity_for(conn, crypto, case_id)
        try:
            out = await kit.with_retries(0).run(
                conn,
                ai_tasks.t06c(pack),
                pack=pack,
                text=wording,
                case_id=case_id,
                names=who.names,
                dates_of_birth=who.dates_of_birth,
            )
        except (InvalidOutput, ProcessingPaused):
            unavailable = True
        else:
            async with conn.cursor() as cur:
                await cur.execute("select term from app.focus_terms where issue_id = %s", (body.issue_id,))
                have = [str(r[0]) for r in await cur.fetchall()]
            added = 0
            for word in focus.clean_model_words(out["terms"], have=have, names=who.names):
                cur3 = await conn.execute(
                    "insert into app.focus_terms (case_id, issue_id, term, origin, created_at)"
                    " values (%s, %s, %s, 'ai', clock_timestamp()) on conflict do nothing returning id",
                    (case_id, body.issue_id, word),
                )
                added += 1 if await cur3.fetchone() else 0
            if added:  # the issue's id only: the words are never written to the trail (rule 6)
                await audit.record(
                    conn, action="focus.term_changed", target=f"focus_issue:{body.issue_id}", case_id=case_id
                )
    return FocusSuggestedOut(unavailable=unavailable, issue=await _one(conn, case_id, pack, body.issue_id))


@router.post("/cases/{case_id}/focus/confirm", response_model=FocusConfirmedOut)
async def confirm_focus(
    case_id: uuid.UUID,
    body: FocusConfirmIn,
    access: Confirm,
    _on: On,
    request: Request,
    conn: DbConn,
) -> FocusConfirmedOut:
    """Record the issues and ticked words as the next focus version, unless they are what the last version holds.
    `seen` says what the expert was shown: 409 `focus_changed`, and nothing recorded, when it is no longer that.
    A case confirmed before may be confirmed with every issue taken out: the version then holds none.
    An issue with no ticked word is confirmed only `without_words` (409 `no_words`): no word is looked for on it."""
    done = await _confirm(
        conn, case_id, await _pack(request, conn, case_id), seen=body.seen, without_words=body.without_words is True
    )
    await _unticked_words_seen(conn, case_id)
    return done


async def _unticked_words_seen(conn: DbConn, case_id: uuid.UUID) -> None:
    """The expert confirmed what the screen showed: which words we unticked, and why. They are no longer counted."""
    await conn.execute(
        "update app.focus_terms set unticked_for_you = false where case_id = %s and unticked_for_you", (case_id,)
    )


async def _refuse_unseen(conn: DbConn, case_id: uuid.UUID, pack: MergedPack, seen: str) -> None:
    if seen != _fingerprint(*await _shown(conn, case_id, pack)):
        raise _changed_since()


def _changed_since() -> ApiError:
    return ApiError("focus_changed", "Something changed since this was shown. Reload to see the latest.", 409)


async def _take_turns(conn: DbConn, case_id: uuid.UUID) -> None:
    """Confirms for one case take turns (a lock held to the end of the transaction): a second one, from a double tap
    or another tab, then sees the version the first recorded and answers that nothing changed."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended('focus_confirm:' || %s::text, 0))", (case_id,))


async def _in_play(conn: DbConn, case_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.focus_issues where case_id = %s and status <> 'removed')", (case_id,)
    )
    row = await cur.fetchone()
    return bool(row and row[0])


def _no_issues() -> ApiError:
    return ApiError("no_issues", "There is no issue to confirm.", 409)


async def _must_read(conn: DbConn, case_id: uuid.UUID, version: int) -> int | None:
    """How many entries `version`, the newest, means reading in full: what its sort stored, or the count for its dates
    while there is none. None when it froze no dates of the expert's own: it had no must-read group."""
    settings = await version_settings(conn, case_id, version)
    if settings is None or settings.period is None or settings.period.source != "expert":
        return None
    if await scoring_status(conn, case_id) == "ready":
        return len(await core_entries(conn, case_id, version))
    counted = await core_preview(conn, case_id, settings.period.start, settings.period.end)
    return counted.total if counted else None


async def _confirm(
    conn: DbConn, case_id: uuid.UUID, pack: MergedPack, seen: str, without_words: bool = False
) -> FocusConfirmedOut:
    await _take_turns(conn, case_id)
    last, period = await _last_version(conn, case_id), await _period(conn, case_id)
    if (last is None or period is None) and not await _in_play(conn, case_id):
        raise _no_issues()
    if period is None:
        raise ApiError("invalid", "Set the period you will read in full first.", 422)
    await conn.execute(
        "update app.focus_issues set status = 'confirmed' where case_id = %s and status = 'suggested'", (case_id,)
    )
    snapshot = await _snapshot(conn, case_id, pack)
    # Looked at after the snapshot: a change another request saves in between is caught here as well.
    await _refuse_unseen(conn, case_id, pack, seen)
    issues, terms = snapshot["issues"], snapshot["terms"]
    if last is not None and _same(last["snapshot"], snapshot) and not _packs_moved_on(last["snapshot"], snapshot):
        # nothing new to record, but scoring that failed or never started is tried again (one waiting job at most)
        retry = await scoring_status(conn, case_id) in ("failed", "idle")
        queued = retry and await queue_focus_scoring(conn, case_id) is not None
        return FocusConfirmedOut(
            version=last["version"], issues=len(issues), words=len(terms), changed=False, scoring_queued=queued
        )
    with_words = {t["issue_id"] for t in terms}
    bare = [i["number"] for i in issues if i["id"] not in with_words]
    if bare and not without_words:  # the refusal undoes the request, so no issue is confirmed on the way
        raise ApiError("no_words", "No words are ticked for some issues.", 409, issues=bare)
    must_read_before = await _must_read(conn, case_id, last["version"]) if last else None  # while it is the newest
    counted = await core_preview(conn, case_id, period.start, period.end) if must_read_before is not None else None
    number = (last["version"] if last else 0) + 1
    await conn.execute(
        "insert into app.focus_versions (case_id, version, snapshot, confirmed_by)"
        " values (%s, %s, %s, app.current_person_id())",
        (case_id, number, Jsonb(snapshot)),
    )
    await audit.record(conn, action="focus.confirmed", target=f"focus_version:{case_id}:{number}", case_id=case_id)
    queued = await queue_focus_scoring(conn, case_id) is not None
    return FocusConfirmedOut(
        version=number,
        issues=len(issues),
        words=len(terms),
        changed=True,
        scoring_queued=queued,
        must_read_before=must_read_before if counted else None,
        must_read_now=counted.total if counted else None,
    )


async def add_focus_words(
    conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID, terms: tuple[str, ...], *, seen: str
) -> int:
    """Add the words collected in a spot check to every issue not removed, as the expert's own ticked words, and
    confirm once: one new version and one sort however many words. Returns the version now in force (the last one when
    every word was already in it). The words show no issue of their own, so none is guessed.

    This is a confirm, so it needs what a confirm needs (an issue, a period) and takes every other change waiting with
    it. A refusal undoes the caller's whole request. The caller has checked the access (`require_case_access`); the
    database checks it again and records `person_id`, the person of the request, on the version.

    `seen` is the `fingerprint` of the `GET /focus` the expert was shown before adding the words: 409 `focus_changed`
    when it is no longer that, and the words we unticked count as looked at once it is confirmed. It is compared before
    the words go in, and the confirm is then held to the same with only these words more, because other tabs and the
    letter job do not wait for it."""
    await _take_turns(conn, case_id)
    # the packs `GET /focus` reads (`create_app` gives the app this same library), not those the jobs were given
    pack = default_library().combine(*await _case_packs(conn, case_id))
    shown = await _shown(conn, case_id, pack)
    if seen != _fingerprint(*shown):
        raise _changed_since()
    if not await _in_play(conn, case_id):  # nothing to hold the words: a confirm would drop them
        raise _no_issues()
    words: dict[str, str] = {}
    for word in (" ".join(term.split()) for term in terms):
        if word:
            words.setdefault(word.lower(), word)  # the first spelling is the one kept
    cur = await conn.execute(
        "select id, coalesce(confirmed_text, text_verbatim) from app.focus_issues"
        " where case_id = %s and status <> 'removed' order by number",
        (case_id,),
    )
    issues = await cur.fetchall()
    for word in words.values():
        for issue_id, wording in issues:
            await _store_if_offered(conn, case_id, issue_id, pack, wording, word)
        cur = await conn.execute(
            "update app.focus_terms set status = 'accepted', chosen = 'typed', retired = false"
            " where issue_id = any(%s) and lower(term) = lower(%s) and status <> 'accepted' returning id",
            ([i for i, _ in issues], word),
        )
        ticked = [r[0] for r in await cur.fetchall()]
        cur = await conn.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin, status, chosen, created_at)"
            " select i.case_id, i.id, %s, 'expert', 'accepted', 'typed', clock_timestamp() from app.focus_issues i"
            " where i.case_id = %s and i.status <> 'removed' and not exists (select 1 from app.focus_terms t"
            " where t.issue_id = i.id and lower(t.term) = lower(%s)) order by i.number"
            # the same word typed elsewhere at this moment: theirs is the row
            " on conflict (issue_id, coalesce(pack_topic_key, ''), lower(term)) do update set status = 'accepted',"
            " chosen = 'typed', retired = false where app.focus_terms.status <> 'accepted' returning id",
            (word, case_id, word),
        )
        for term_id in ticked + [r[0] for r in await cur.fetchall()]:
            await audit.record(conn, action="focus.term_changed", target=f"focus_term:{term_id}", case_id=case_id)
    done = await _confirm(conn, case_id, pack, seen=_fingerprint(*shown, adding=words))
    await _unticked_words_seen(conn, case_id)
    return done.version
