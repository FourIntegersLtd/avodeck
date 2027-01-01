"""A case's confirmed focus (decision 0039): the issues the expert confirmed and the words that find them.

Slice C records issues and terms and the expert confirms them as a numbered version (`focus_versions`, append-only);
the reader and the report read what was confirmed through these functions:

- `current_focus_version(conn, case_id)`: the newest confirmed version, or None.
- `has_confirmed_focus(conn, case_id)`: whether the case has one. A case without it keeps reading every page.
- `accepted_terms(conn, case_id, version=None)`: the terms the expert accepted in a version (the current one unless
  named), each with the abbreviations and fact kinds of its pack topic, read from the case's packs (rule 11).
- `focus_index_date(conn, case_id, version=None)`: the date of the event the case is about that the expert gave when
  confirming a version (the current one unless named), or None. Read from the snapshot's `index_date` (`YYYY-MM-DD`);
  a missing, null or malformed value gives None. The pack's `always_show.days_around_index` is the window around it.
- `version_settings(conn, case_id, version=None)`: what a version froze when it was confirmed (`FocusSettings`, decision
  0048): the period of the must-read core, the pack versions, the rule set and the routes. `frozen_settings(pack,
  start, end, routes=...)` builds the snapshot keys it reads; setup merges them into the snapshot on confirm.
- `enabled_routes(conn, case_id)`: the searches a confirm freezes now, and `meaning_by_entry_on(conn, case_id)`: whether
  the meaning search is the one of each entry. Each new search has its own flag beneath `focus_filter`.
- `focus_issues(conn, case_id, version=None)`: the issues the expert confirmed in a version, in number order.
- `unticked_for_you_count(conn, case_id)`: how many words we unticked for the expert (migration 0384) that they have not
  looked at since. Until they confirm, the records may still be sorted by those words. The report passes
  `include_removed_issues=True`: the version in force holds an issue taken out until the next confirm.
- `spot_check_intended(conn, case_id)`: how many entries that spot check is meant to cover (the sample size
  `SPOT_CHECK_SAMPLE_SIZE`, or the whole not-matched pile when smaller, pages set aside counted): more than the
  outcome's `drawn` when pages set aside left too few to draw.
- `spot_check_outcome(conn, case_id)`: the current version's spot check, as the report states it: done or not,
  how many entries were drawn and how many were marked relevant and not relevant. Read from the one
  `focus_spot_checks` row of (case, current version). Done means that row exists and every drawn entry has an answer
  (a draw of no entries, from an empty not-matched pile, is done). Not done when the case has no confirmed version or
  no row yet (the sorting is not finished).
- `spot_check_history(conn, case_id)`: the same outcome for every version that has a check, oldest first, so a record
  found in an earlier sample is never replaced by a later clean one.
- `CoreEntry`, `EntryRaise` and `RouteRun`: the shapes of a must-read entry, one route's raise of one entry and the
  record of one route's run (decision 0048). `routes_settled(routes, runs)`: whether every enabled route has a run.
- `core_entries(conn, case_id, version=None)`, `entry_raises(...)` and `route_runs(...)`: those records for a version
  (default: the current one), written by slice A's sort. `entry_raises` holds each place found, with the label of a
  mention that reads as absent, past or about the family: show neither the words nor the label of an entry before its
  page is recorded as read (rule 3). Empty for a version sorted before the records existed.
- `core_reason(...)`: the one rule for why an entry is in the must-read core. `core_preview(conn, case_id, start, end)`:
  how many entries it gives for a period not confirmed yet, by reason, and how many pages have to be read because
  their entries could not be listed (`CorePreview`). It writes nothing.

- `entry_bands(conn, case_id, version=None)`: the piles (match, possible, always, unreadable, none) of a version with
  counts and each scored entry's matched word ids; `scoring_status(conn, case_id)`: whether the sorting is ready (a
  sort under way or failed is never ready, even when an earlier one left scores, and every route the version froze
  must have a run record; it also waits for an AI read job under way, but only the sort's own job can fail the sort).
  `sorting_again(conn, case_id)`: whether that sort under way is a further one of the same version, so a screen that
  only shows the order may go on showing the last finished one and say that it is being updated.
  Slice A writes the scores; the reader reads them here and never imports pipeline code.

- `on_for_case(conn, case_id)`: whether focused review is on for the case: the staff flag `focus_filter` is on for the
  case's named expert AND the case's own choice is on. That choice is saved with the case when it is made, from the
  named expert's account default (migration 0092), so changing the default later changes no case that exists. Routes
  and jobs both call it; a job reads the same answer as the expert's own request.
- `case_focus(conn, case_id)`: the parts of that answer (`CaseFocus`: flag on, the case's choice and who set it and
  when, the account default, and `on`), for the screens that show the switch.
- `core_basis(conn, case_id, pack=None)` and `core_rules(pack)`: what decides today which entries are core, which
  slice A records on the ledger and `review_obligations.ledger_state` compares (migration 0188).
- `require_focus_on`: a route dependency, like `flags.require_flag`: 404 until `on_for_case` is true for the
  path's case.
- `set_case_choice(conn, case_id, enabled)`: records the case's own choice for the named expert (action
  `question.confirm`); None when the caller may not. It does not read the flag: the route gates on it. Nothing here
  deletes anything: switching a case off keeps every focus row, and switching it on again picks up the same version.

- `priority_level(evidence, levels)` and `entry_priorities(conn, case_id, version=None)`: the neutral level, 1 to 5,
  each entry of a version is ordered by before its page is read (seventh review C.1). The levels and what puts an entry
  on each are the pack's (`focus_priority_levels`); none is named here. An entry with no evidence takes the last.

They run on the caller's connection under row-level security: someone who cannot see the case's content gets
None, False and []. The words are the case's own, so nothing here is logged.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal, Self, get_args

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict, NonNegativeInt, StringConstraints, model_validator

from app.core import packs
from app.core.contracts.record_entries import entries_unread_pages
from app.core.contracts.set_aside import not_set_aside_sql
from app.core.errors import ApiError
from app.core.http import DbConn
from app.core.jobs import JobRegistry, registry

SCORE_FOCUS = "score_focus"
READ_FOCUS = "read_focus_entries"  # the AI read of what no other search raised; follows the sort
FOCUS_FLAG = "focus_filter"  # the staff kill switch; the user's choice sits beneath it


class CaseFocus(BaseModel):
    """Focused review for one case, in parts and resolved. `flag_on`: the staff flag is on for the case's named expert.
    `case_choice`: the choice saved on this case, with `set_by` and `set_at` (None only for someone who cannot see the
    case). `account_default`: what the named expert's next new case will start with. `on`: the flag is on AND the
    case's choice is on. Every case has a row once migration 0092 has run; the default stands in for a missing one only
    so that this code, live a moment before that migration, turns no case off."""

    model_config = ConfigDict(frozen=True)

    flag_on: bool = False
    case_choice: bool | None = None
    account_default: bool = False
    set_by: uuid.UUID | None = None
    set_at: datetime | None = None
    on: bool = False


async def case_focus(conn: AsyncConnection, case_id: uuid.UUID) -> CaseFocus:
    """The parts of the answer and the resolved `on`, on the caller's connection (a request or the case's own job).
    Someone who cannot see the case gets the all-off answer."""
    cur = await conn.execute(
        "select app.case_expert_flag(%s, %s), c.enabled, c.set_by, c.set_at, app.case_expert_focus_default(%s)"
        " from (select 1) x left join app.focus_case_choices c on c.case_id = %s",
        (case_id, FOCUS_FLAG, case_id, case_id),
    )
    row = await cur.fetchone()
    assert row is not None
    flag_on, choice, set_by, set_at, default = bool(row[0]), row[1], row[2], row[3], bool(row[4])
    return CaseFocus(
        flag_on=flag_on,
        case_choice=choice,
        account_default=default,
        set_by=set_by,
        set_at=set_at,
        on=flag_on and (default if choice is None else bool(choice)),
    )


async def on_for_case(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    return (await case_focus(conn, case_id)).on


def core_rules(pack: packs.MergedPack) -> str:
    """One short value for what the pack always puts in the must-read core: a change of it is a change of this."""
    always = pack.focus_always_show()
    rules = [sorted(always["entry_kinds"]), sorted(always["source_types"]), always.get("days_around_index", 0)]
    return hashlib.sha256(json.dumps(rules).encode()).hexdigest()[:16]


async def core_basis(conn: AsyncConnection, case_id: uuid.UUID, pack: packs.MergedPack | None = None) -> str:
    """What decides today which entries of the case are core, as `case_review_ledgers.core_basis` holds it (migration
    0188): `off`; `on:<focus version>:<core_rules>`; or `unset:<focus version>:` when focused review is on and core
    cannot be worked out, because the expert has set no period or the packs are not loaded."""
    if not await on_for_case(conn, case_id):
        return "off"
    current = await current_focus_version(conn, case_id)
    version = None if current is None else current.version
    settings = None if version is None else await version_settings(conn, case_id, version)
    cur = await conn.execute(
        "select id from app.focus_versions where case_id = %s and version = %s", (case_id, version)
    )
    row = await cur.fetchone()
    version_id = "" if row is None else str(row[0])
    pack = pack or await _pack_for_case(conn, case_id)
    if pack is None or settings is None or settings.period is None or settings.period.source != "expert":
        return f"unset:{version_id}:"
    return f"on:{version_id}:{core_rules(pack)}"


async def require_focus_on(case_id: uuid.UUID, conn: DbConn) -> None:
    """A route dependency: 404 until focused review is on for the path's case."""
    if not await on_for_case(conn, case_id):
        raise ApiError("not_found", "Not found.", 404)


async def set_case_choice(conn: AsyncConnection, case_id: uuid.UUID, enabled: bool) -> CaseFocus | None:
    """Record the case's own choice, as the signed-in person: the named expert (`question.confirm`). None when the
    caller may not (the route answers 404 or 403). One row per case; a later choice changes it and its time."""
    cur = await conn.execute("select app.can_access_case(%s, 'question.confirm')", (case_id,))
    allowed = await cur.fetchone()
    if not (allowed and allowed[0]):
        return None
    await conn.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, %s, app.current_person_id())"
        " on conflict (case_id) do update set enabled = excluded.enabled, set_by = excluded.set_by",
        (case_id, enabled),
    )
    return await case_focus(conn, case_id)


async def queue_focus_scoring(
    conn: AsyncConnection, case_id: uuid.UUID, jobs: JobRegistry = registry
) -> uuid.UUID | None:
    """Queue the scoring of the case's newest confirmed focus, on the caller's connection (the request's transaction).

    Slice C calls this when the expert confirms the issues; it cannot import the pipeline slice, which owns and
    registers the `score_focus` kind. Returns the job id, or None when no slice has registered that kind. It does not
    read the `focus_filter` flag: callers gate on it (the confirm route answers 404 while it is off; the pipeline's
    `enqueue_focus_scoring` checks it). One job waits per case: a job still queued reads the newest version when it
    starts, so a second request returns it; a job already running may have read an older version, so it does not
    count and a new one is queued. The reused job's row is locked (`app.lock_queued_job`, migration 0084) until the
    request commits, so the worker's claim (a plain `update ... where status = 'queued'`, which waits on a row lock)
    starts only after the new version is visible and its handler reads it."""
    return await _queue_once(conn, case_id, SCORE_FOCUS, jobs)


async def queue_focus_reading(
    conn: AsyncConnection, case_id: uuid.UUID, jobs: JobRegistry = registry
) -> uuid.UUID | None:
    """Queue the AI read of the entries no other search raised, one waiting job per case as above. The sort queues it
    in the transaction that stores its piles, when the version froze `ai_read` and its flag is on."""
    return await _queue_once(conn, case_id, READ_FOCUS, jobs)


async def _queue_once(conn: AsyncConnection, case_id: uuid.UUID, kind: str, jobs: JobRegistry) -> uuid.UUID | None:
    if kind not in jobs.kinds:
        return None
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{kind}:{case_id}",))
    cur = await conn.execute("select app.lock_queued_job(%s, %s)", (case_id, kind))
    waiting = await cur.fetchone()
    if waiting is not None and waiting[0] is not None:
        return uuid.UUID(str(waiting[0]))
    return await jobs.enqueue(conn, case_id, kind)


class FocusVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    case_id: uuid.UUID
    version: int
    confirmed_by: uuid.UUID
    confirmed_at: datetime


class AcceptedTerm(BaseModel):
    """One accepted term. `origin` is `pack`, `ai` or `expert` as stored on `focus_terms.origin`: the snapshot's own
    value, else (a version confirmed before the snapshot carried it) the term row's, else None. `topic_key` is None
    for the expert's own words; `abbreviations` and `fact_kinds` are the pack topic's (empty for the expert's own
    words, and for a topic the pack no longer has). `chosen`: the expert `typed` the word or `ticked` it; None for a
    version confirmed before that was recorded, which must not be read as either."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    issue_id: uuid.UUID
    term: str
    topic_key: str | None = None
    abbreviations: tuple[str, ...] = ()
    fact_kinds: tuple[str, ...] = ()
    origin: str | None = None
    chosen: Literal["typed", "ticked"] | None = None


class FocusIssue(BaseModel):
    """An issue as confirmed in a version: its number in the instruction letter's order and the letter's words."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    number: int
    text: str


SPOT_CHECK_SAMPLE_SIZE = 100  # entries drawn from the not-matched pile (slice B draws; the report states a short draw)
SPOT_CHECK_OLD_SAMPLE_SIZE = 5  # the rule before decision 0048: a draw stored with no size of its own follows it


class SpotCheckOutcome(BaseModel):
    """The spot check of the records that did not match the issues, for the current focus version."""

    model_config = ConfigDict(frozen=True)

    done: bool
    drawn: int = 0
    relevant: int = 0
    not_relevant: int = 0


class VersionSpotCheck(SpotCheckOutcome):
    """The spot check of one focus version, named."""

    version: int
    focus_version_id: uuid.UUID
    sample_size: int = SPOT_CHECK_OLD_SAMPLE_SIZE  # the rule it was drawn under; the pile itself may have been smaller
    entry_ids: tuple[uuid.UUID, ...] = ()  # the entries drawn; some may be gone since, when pages are read again
    words_waiting: int = 0  # words added during it and not applied yet; applying them makes a new version


RouteKey = Literal["words", "codes", "meaning", "rules", "ai_read"]
ROUTES: tuple[RouteKey, ...] = get_args(RouteKey)
FIRST_ROUTES: tuple[RouteKey, ...] = ("words", "meaning")  # what ran before versions recorded their routes
FOCUS_RULE_SET = 2  # the rules a sort follows; 1 is every version confirmed before the number was recorded

# The flag of each search that did not run before decision 0048, beneath `FOCUS_FLAG` (migration 0091). The meaning
# search ran before, over whole pages; its flag swaps that for the search of each entry, so it adds no route.
ROUTE_FLAGS: dict[RouteKey, str] = {"codes": "focus_codes", "rules": "focus_rules", "ai_read": "focus_ai_read"}
MEANING_FLAG = "focus_meaning"

CoreReason = Literal["period", "undated", "kind", "source"]
MentionLabel = Literal["negated", "historical", "family"]  # none of them lowers an entry; None is a plain mention
RouteStatus = Literal["ran", "partial", "failed", "off"]
ReasonKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,59}$")]  # a pack key, never prose


class FocusPeriod(BaseModel):
    """The days the must-read core covers, both ends included. `source`: the expert set it, or (a version with no
    period) it is the pack's days either side of the index date."""

    model_config = ConfigDict(frozen=True)

    start: date
    end: date
    source: Literal["expert", "index_date"]


class FocusSettings(BaseModel):
    """What a version froze. `period` is None when it has neither a period nor an index date with a pack window.
    `pack_versions` (layer to `code@version`) is None for a version confirmed before it was recorded.
    `meaning_by_entry`: the route `meaning` compares each entry with the pack's questions, not each whole page."""

    model_config = ConfigDict(frozen=True)

    period: FocusPeriod | None = None
    pack_versions: dict[str, str] | None = None
    rule_set: int = 1
    routes: tuple[RouteKey, ...] = FIRST_ROUTES
    meaning_by_entry: bool = False


class CoreEntry(BaseModel):
    """An entry the expert must read whatever the routes find, and why. Kept apart from the piles."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entry_id: uuid.UUID
    reason: CoreReason


class EntryRaise(BaseModel):
    """One route's raise of one entry. There is no way to say that an entry was lowered. Ids and keys only, never the
    words (rule 6); whoever writes one has checked the word ids against the entry's own words (rule 2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entry_id: uuid.UUID
    route: RouteKey
    reason_key: ReasonKey | None = None
    mention: MentionLabel | None = None
    term_id: uuid.UUID | None = None
    word_ids: tuple[str, ...] = ()
    model_id: str | None = None
    prompt_version: str | None = None

    @model_validator(mode="after")
    def _says_what_it_rests_on(self) -> Self:
        if self.route == "words" and self.term_id is None:
            raise ValueError("a words raise names its term")
        if self.route != "words" and self.reason_key is None:
            raise ValueError("a raise names its reason")
        if self.route in ("words", "codes", "ai_read") and not self.word_ids:
            raise ValueError("this route's raise cites its words")
        if self.route == "ai_read" and not (self.model_id and self.prompt_version):
            raise ValueError("an AI raise names its model and prompt version")
        return self


class RouteRun(BaseModel):
    """The record of one route in one sort. `not_covered` counts entries the route should have looked at and could
    not: with any, the route did not fully run, so it is `partial` or `failed`, never `ran`. `rules_changed`: this sort
    used other pack versions than the version froze when it was confirmed. It only added to what was there, and the
    report states it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    route: RouteKey
    status: RouteStatus
    considered: NonNegativeInt = 0
    raised: NonNegativeInt = 0
    not_covered: NonNegativeInt = 0
    started_at: datetime
    finished_at: datetime
    rules_changed: bool = False

    @model_validator(mode="after")
    def _counts_fit_the_status(self) -> Self:
        if self.status == "ran" and self.not_covered:
            raise ValueError("a route that left entries out did not fully run")
        if self.status == "off" and (self.considered or self.raised):
            raise ValueError("a route that is off looked at nothing")
        return self


def routes_settled(routes: Iterable[RouteKey], runs: Iterable[RouteRun]) -> bool:
    """Whether every enabled route has a run record, whatever its status: a route that failed or was off is stated on
    the screen and in the report, it does not hold up the spot check."""
    return set(routes) <= {run.route for run in runs}


async def _flags_beneath(conn: AsyncConnection, case_id: uuid.UUID, keys: Sequence[str]) -> set[str]:
    """Those of `keys` that are on for the case's named expert, whoever asks; none while `focus_filter` is off."""
    cur = await conn.execute(
        "select k from unnest(%s::text[]) as k where app.case_expert_flag(%s, %s) and app.case_expert_flag(%s, k)",
        (list(keys), case_id, FOCUS_FLAG, case_id),
    )
    return {row[0] for row in await cur.fetchall()}


async def enabled_routes(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[RouteKey, ...]:
    """The searches a version confirmed now freezes, in the order of `ROUTES`: the first ones always, each new one only
    when its flag is on."""
    on = await _flags_beneath(conn, case_id, list(ROUTE_FLAGS.values()))
    return tuple(r for r in ROUTES if r in FIRST_ROUTES or ROUTE_FLAGS.get(r) in on)


async def meaning_by_entry_on(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether a version confirmed now compares each entry by meaning, not each whole page (flag `focus_meaning`)."""
    return bool(await _flags_beneath(conn, case_id, [MEANING_FLAG]))


def frozen_settings(
    pack: packs.MergedPack,
    start: date,
    end: date,
    *,
    routes: Sequence[RouteKey] = FIRST_ROUTES,
    meaning_by_entry: bool = False,
) -> dict[str, Any]:
    """The snapshot keys a confirm freezes, as `version_settings` reads them. ValueError when the period ends before it
    starts or a route is unknown. `meaning_by_entry` is written only when it is on, so a version made before it existed
    is not a change by itself."""
    if start > end:
        raise ValueError("the period ends before it starts")
    if not set(routes) <= set(ROUTES):
        raise ValueError("unknown route")
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "pack_versions": dict(pack.versions),
        "rule_set": FOCUS_RULE_SET,
        "routes": [r for r in ROUTES if r in routes],
        **({"meaning_by_entry": True} if meaning_by_entry else {}),
    }


async def version_settings(
    conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None
) -> FocusSettings | None:
    """What `version` (default: the current one) froze; None when there is no such version or the caller cannot see it.

    A version with no period that can be read falls back to the days either side of its index date that the case's
    pack gives today (versions confirmed before the period existed did not freeze that number). A stored date
    that cannot be read counts as none given."""
    cur = await conn.execute(
        "select snapshot from app.focus_versions where case_id = %s and (%s::int is null or version = %s)"
        " order by version desc limit 1",
        (case_id, version, version),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    snapshot = row[0]
    start, end = _iso_date(snapshot.get("period_start")), _iso_date(snapshot.get("period_end"))
    if start is not None and end is not None and start <= end:
        period: FocusPeriod | None = FocusPeriod(start=start, end=end, source="expert")
    else:
        period = await _period_around(conn, case_id, _iso_date(snapshot.get("index_date")))
    if "rule_set" not in snapshot:
        return FocusSettings(period=period)
    return FocusSettings(
        period=period,
        pack_versions=snapshot.get("pack_versions"),
        rule_set=snapshot["rule_set"],
        routes=tuple(snapshot.get("routes", ())),
        meaning_by_entry=snapshot.get("meaning_by_entry") is True,
    )


async def _period_around(conn: AsyncConnection, case_id: uuid.UUID, index: date | None) -> FocusPeriod | None:
    """The pack's days either side of the index date; None without a date, or when the pack has no such window."""
    pack = await _pack_for_case(conn, case_id) if index is not None else None
    days = int(pack.focus_always_show()["days_around_index"]) if pack is not None else 0
    if index is None or days <= 0:
        return None
    try:
        return FocusPeriod(start=index - timedelta(days=days), end=index + timedelta(days=days), source="index_date")
    except OverflowError:  # a date at the edge of the calendar
        return None


def _iso_date(raw: Any) -> date | None:
    """A stored `YYYY-MM-DD` value as a date; None for anything else."""
    if not isinstance(raw, str) or len(raw) != 10:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


async def current_focus_version(conn: AsyncConnection, case_id: uuid.UUID) -> FocusVersion | None:
    cur = await conn.execute(
        "select id, case_id, version, confirmed_by, created_at from app.focus_versions"
        " where case_id = %s order by version desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return FocusVersion(id=row[0], case_id=row[1], version=row[2], confirmed_by=row[3], confirmed_at=row[4])


async def has_confirmed_focus(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    return await current_focus_version(conn, case_id) is not None


async def accepted_terms(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[AcceptedTerm]:
    """The terms accepted in `version` (default: the current one), in the order the snapshot lists them.

    [] when the case has no such version or the caller cannot see it."""
    if version is None:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case_id,)
        )
    else:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s and version = %s", (case_id, version)
        )
    row = await cur.fetchone()
    if row is None:
        return []
    topics = await _topics_for_case(conn, case_id)
    items = row[0].get("terms", [])
    stored: dict[str, str] = {}
    if any("origin" not in item for item in items):
        # A version confirmed before the snapshot carried each term's origin: read it from the term row, if it remains.
        cur = await conn.execute(
            "select id::text, origin from app.focus_terms where case_id = %s and id = any(%s)",
            (case_id, [uuid.UUID(str(item["id"])) for item in items if "origin" not in item]),
        )
        stored = {str(r[0]): str(r[1]) for r in await cur.fetchall()}
    found: list[AcceptedTerm] = []
    for item in items:
        topic = topics.get(item.get("pack_topic_key") or "", {})
        found.append(
            AcceptedTerm(
                id=item["id"],
                issue_id=item["issue_id"],
                term=item["term"],
                topic_key=item.get("pack_topic_key"),
                origin=item.get("origin") or stored.get(str(item["id"])),
                chosen=item.get("chosen"),
                abbreviations=tuple(topic.get("abbreviations", ())),
                fact_kinds=tuple(topic.get("fact_kinds", ())),
            )
        )
    return found


async def focus_index_date(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> date | None:
    """The index date in `version`'s snapshot (default: the current one), or None.

    None when the case has no such version or the caller cannot see it, and when the snapshot has no `index_date`,
    holds null, or holds anything but a `YYYY-MM-DD` date (older snapshots have no key). Never raises on the value."""
    if version is None:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case_id,)
        )
    else:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s and version = %s", (case_id, version)
        )
    row = await cur.fetchone()
    if row is None:
        return None
    return _iso_date(row[0].get("index_date"))


async def focus_issues(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[FocusIssue]:
    """The issues confirmed in `version` (default: the current one), in number order.

    [] when the case has no such version or the caller cannot see it."""
    if version is None:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case_id,)
        )
    else:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s and version = %s", (case_id, version)
        )
    row = await cur.fetchone()
    if row is None:
        return []
    found = [
        FocusIssue(id=item["id"], number=int(item["number"]), text=str(item["text"]))
        for item in row[0].get("issues", [])
    ]
    return sorted(found, key=lambda i: i.number)


async def spot_check_outcome(conn: AsyncConnection, case_id: uuid.UUID) -> SpotCheckOutcome:
    """The current version's spot check, from its one `focus_spot_checks` row (migration 0231).

    `drawn` is the number of drawn entries; `relevant` and `not_relevant` count the answers. Done when the row exists
    and every drawn entry is answered: a draw of no entries counts as done (an empty pile has nothing to sample, F134).
    Not done when the case has no confirmed version or no draw row exists yet (the sorting is not finished, F132)."""
    current = await current_focus_version(conn, case_id)
    checks = await spot_check_history(conn, case_id) if current is not None else []
    if current is None or not checks or checks[-1].focus_version_id != current.id:
        return SpotCheckOutcome(done=False)
    found = checks[-1]
    return SpotCheckOutcome(
        done=found.done, drawn=found.drawn, relevant=found.relevant, not_relevant=found.not_relevant
    )


async def spot_check_history(conn: AsyncConnection, case_id: uuid.UUID) -> list[VersionSpotCheck]:
    """The spot check of every version that has one, oldest first: a record found in an earlier sample stays on
    record when a later version draws a clean one. [] when there is none or the caller cannot see the case."""
    cur = await conn.execute(
        "select v.version, v.id, cardinality(c.entry_ids), count(*) filter (where a.value = 'relevant'),"
        " count(*) filter (where a.value = 'not_relevant'), coalesce(c.sample_size, %s),"
        " case when c.words_applied_at is null then cardinality(c.words) else 0 end, c.entry_ids"
        " from app.focus_spot_checks c join app.focus_versions v on v.id = c.focus_version_id"
        " left join lateral jsonb_each_text(c.answers) a on true"
        " where c.case_id = %s group by c.id, v.id order by v.version",
        (SPOT_CHECK_OLD_SAMPLE_SIZE, case_id),
    )
    return [
        VersionSpotCheck(
            version=version,
            focus_version_id=version_id,
            done=relevant + not_relevant == drawn,
            drawn=drawn,
            relevant=relevant,
            not_relevant=not_relevant,
            sample_size=sample_size,
            words_waiting=waiting,
            entry_ids=tuple(entry_ids),
        )
        for version, version_id, drawn, relevant, not_relevant, sample_size, waiting, entry_ids in await cur.fetchall()
    ]


async def spot_check_intended(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """How many entries the current version's spot check is meant to cover: the sample size, or the whole not-matched
    pile when it is smaller. The must-read core is read in full, so it is not in the pile to sample. The pile here
    counts entries on pages set aside (the piles a reader sees leave those out), so an outcome whose `drawn` is below
    this number is a check smaller than intended. 0 with no version."""
    current = await current_focus_version(conn, case_id)
    if current is None:
        return 0
    cur = await conn.execute(
        "select count(*) from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id"
        " where s.case_id = %s and s.focus_version_id = %s and s.band = 'none' and not s.core",
        (case_id, current.id),
    )
    row = await cur.fetchone()
    return min(SPOT_CHECK_SAMPLE_SIZE, int(row[0]) if row else 0)


async def _pack_for_case(conn: AsyncConnection, case_id: uuid.UUID) -> packs.MergedPack | None:
    """The case's packs merged; None if the case cannot be seen or its packs are not loaded."""
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    case = await cur.fetchone()
    if case is None:
        return None
    try:
        return packs.default_library().combine(str(case[0]), str(case[1]), str(case[2]))
    except packs.PackError:
        return None


async def _topics_for_case(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """The case's pack topics by key; none if the case cannot be seen or its packs are not loaded."""
    pack = await _pack_for_case(conn, case_id)
    return {} if pack is None else {str(t["key"]): t for t in pack.focus_topics()}


BANDS = ("match", "possible", "always", "unreadable", "none")
ScoringStatus = Literal["none", "idle", "scoring", "failed", "ready"]


class MatchedWords(BaseModel):
    """Words that put an entry in a pile: the term, the page and the word ids (never the words themselves)."""

    model_config = ConfigDict(frozen=True)

    term_id: uuid.UUID
    page_id: uuid.UUID
    word_ids: tuple[str, ...]


class EntryPile(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: uuid.UUID
    band: str
    score: float
    matched: tuple[MatchedWords, ...] = ()


class EntryBands(BaseModel):
    """The piles of one focus version: a count for each band (zero when empty) and every scored entry in page order,
    pages set aside left out (`set_aside.py`: a copy only suggested is still here). `version` is None when the
    case has no such version."""

    model_config = ConfigDict(frozen=True)

    version: int | None = None
    focus_version_id: uuid.UUID | None = None
    counts: dict[str, int] = {band: 0 for band in BANDS}
    rows: list[EntryPile] = []


async def entry_bands(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> EntryBands:
    """The piles for `version` (default the current one), read from `entry_focus_scores` (slice A writes it).

    Ids, bands and numbers only. Runs on the caller's connection under row-level security: someone who cannot see
    the case's content gets no version and no rows."""
    if version is None:
        found = await current_focus_version(conn, case_id)
    else:
        cur = await conn.execute(
            "select id, case_id, version, confirmed_by, created_at from app.focus_versions"
            " where case_id = %s and version = %s",
            (case_id, version),
        )
        row = await cur.fetchone()
        found = (
            None
            if row is None
            else FocusVersion(id=row[0], case_id=row[1], version=row[2], confirmed_by=row[3], confirmed_at=row[4])
        )
    if found is None:
        return EntryBands()
    cur = await conn.execute(
        "select s.entry_id, s.band, s.score, s.matched from app.entry_focus_scores s"
        " join app.record_entries e on e.id = s.entry_id join app.pages p on p.id = e.page_id"
        " where s.case_id = %s and s.focus_version_id = %s and "
        + not_set_aside_sql("p")
        + " order by p.bundle_page_no, e.first_n",
        (case_id, found.id),
    )
    rows: list[EntryPile] = []
    counts = {band: 0 for band in BANDS}
    for entry_id, band, score, matched in await cur.fetchall():
        counts[band] += 1
        rows.append(
            EntryPile(
                entry_id=entry_id,
                band=band,
                score=float(score),
                matched=tuple(
                    MatchedWords(
                        term_id=m["term_id"], page_id=m["page_id"], word_ids=tuple(str(w) for w in m["word_ids"])
                    )
                    for m in matched
                ),
            )
        )
    return EntryBands(version=found.version, focus_version_id=found.id, counts=counts, rows=rows)


async def _version_id(conn: AsyncConnection, case_id: uuid.UUID, version: int | None) -> uuid.UUID | None:
    cur = await conn.execute(
        "select id from app.focus_versions where case_id = %s and (%s::int is null or version = %s)"
        " order by version desc limit 1",
        (case_id, version, version),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def core_entries(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[CoreEntry]:
    """The must-read core of `version` (default: the current one) in page order, pages set aside left out. [] when
    there is no such version, it is not sorted, or the caller cannot see the case's content."""
    cur = await conn.execute(
        "select s.entry_id, s.core_reason from app.entry_focus_scores s"
        " join app.record_entries e on e.id = s.entry_id join app.pages p on p.id = e.page_id"
        " where s.case_id = %s and s.focus_version_id = %s and s.core and "
        + not_set_aside_sql("p")
        + " order by p.bundle_page_no, e.first_n",
        (case_id, await _version_id(conn, case_id, version)),
    )
    return [CoreEntry(entry_id=r[0], reason=r[1]) for r in await cur.fetchall()]


async def unticked_for_you_count(
    conn: AsyncConnection, case_id: uuid.UUID, *, include_removed_issues: bool = False
) -> int:
    """How many words of the issues in play Avodeck had ticked by itself, has unticked (migration 0384), and the expert
    has not looked at since. 0 when the caller cannot see the case's content.

    `include_removed_issues` also counts those on issues the expert has taken out. The report needs it: the version in
    force still holds such an issue and its words until the next confirm, which clears the mark on all of them."""
    cur = await conn.execute(
        "select count(*) from app.focus_terms t join app.focus_issues i on i.id = t.issue_id"
        " where t.case_id = %s and t.unticked_for_you and t.status = 'removed' and (%s or i.status <> 'removed')",
        (case_id, include_removed_issues),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


def core_reason(
    event_date: date | None,
    kind: str,
    source_type: str | None,
    period: FocusPeriod | None,
    *,
    always_kinds: Collection[str],
    always_source_types: Collection[str],
) -> CoreReason | None:
    """Why the expert must read an entry whatever the searches find: the first reason that applies, or None.
    `always_kinds` and `always_source_types` are what the case's pack always shows (`focus_always_show`)."""
    if event_date is None:
        return "undated"
    if period is not None and period.start <= event_date <= period.end:
        return "period"
    if kind in always_kinds:
        return "kind"
    if source_type is not None and source_type in always_source_types:
        return "source"
    return None


class CorePreview(BaseModel):
    """How many entries would be in the must-read core. Each is counted once, under its first reason (`core_reason`),
    so the four add up to `total`. `pages_not_listed` counts pages, not entries, and is not in `total`: pages whose
    entries could not be listed have no entry to be in the core, and must be read too (decision 0048)."""

    model_config = ConfigDict(frozen=True)

    total: NonNegativeInt = 0
    period: NonNegativeInt = 0
    undated: NonNegativeInt = 0
    kind: NonNegativeInt = 0
    source: NonNegativeInt = 0
    pages_not_listed: NonNegativeInt = 0


async def core_preview(conn: AsyncConnection, case_id: uuid.UUID, start: date, end: date) -> CorePreview | None:
    """How much the expert would have to read in full with this period, pages set aside left out. Read only.

    It promises the core that a sort run now would store for this period, under the case's packs as they are loaded
    now. It does not promise what is stored later: entries still being found are not counted yet, a page tried again
    may gain entries, the packs may change before the confirm, and a confirm that writes no new version sorts nothing
    and keeps the core stored earlier. It counts what must be read, whether or not it has been read.

    None when the caller may not see the case's records (`case.view_content`; seeing that the case exists is not
    enough) or its packs are not loaded: that is not a count of nothing. ValueError when the period ends before it
    starts."""
    if start > end:
        raise ValueError("the period ends before it starts")
    cur = await conn.execute("select app.can_access_case(%s, 'case.view_content')", (case_id,))
    allowed = await cur.fetchone()
    if not (allowed and allowed[0]):
        return None
    pack = await _pack_for_case(conn, case_id)
    if pack is None:
        return None
    always = pack.focus_always_show()
    period = FocusPeriod(start=start, end=end, source="expert")
    cur = await conn.execute(
        "select e.event_date, e.kind, p.source_type, count(*)"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and "
        + not_set_aside_sql("p")
        + " group by e.event_date, e.kind, p.source_type",
        (case_id,),
    )
    counts: dict[CoreReason, int] = dict.fromkeys(get_args(CoreReason), 0)
    for event_date, kind, source_type, entries in await cur.fetchall():
        reason = core_reason(
            event_date,
            kind,
            source_type,
            period,
            always_kinds=always["entry_kinds"],
            always_source_types=always["source_types"],
        )
        if reason is not None:
            counts[reason] += entries
    not_listed = len(await entries_unread_pages(conn, case_id))
    return CorePreview(total=sum(counts.values()), **counts, pages_not_listed=not_listed)


async def entry_raises(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[EntryRaise]:
    """Every raise of `version` (default: the current one): by page, entry and route, a route's places in the order
    they stand on the page, pages set aside left out. [] when there is none or the caller cannot see the content."""
    cur = await conn.execute(
        "select r.entry_id, r.route, r.reason_key, r.mention, r.term_id, r.word_ids, r.model_id, r.prompt_version"
        " from app.entry_focus_raises r"
        " join app.record_entries e on e.id = r.entry_id join app.pages p on p.id = e.page_id"
        " left join app.ocr_words w on w.page_id = e.page_id and w.word_id = r.word_ids[1]"
        " where r.case_id = %s and r.focus_version_id = %s and "
        + not_set_aside_sql("p")
        + " order by p.bundle_page_no, e.first_n, array_position(%s::text[], r.route), w.n, r.term_id, r.reason_key,"
        " r.id",
        (case_id, await _version_id(conn, case_id, version), list(ROUTES)),
    )
    return [
        EntryRaise(
            entry_id=r[0],
            route=r[1],
            reason_key=r[2],
            mention=r[3],
            term_id=r[4],
            word_ids=tuple(r[5]),
            model_id=r[6],
            prompt_version=r[7],
        )
        for r in await cur.fetchall()
    ]


async def route_runs(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[RouteRun]:
    """How each route of `version` (default: the current one) went, in the order of `ROUTES`. [] when the version has
    no run recorded or the caller cannot see the case's content."""
    cur = await conn.execute(
        "select r.route, r.status, r.considered, r.raised, r.not_covered, r.started_at, r.finished_at,"
        " coalesce(r.pack_versions <> nullif(v.snapshot -> 'pack_versions', 'null'::jsonb), false)"
        " from app.focus_route_runs r join app.focus_versions v on v.id = r.focus_version_id"
        " where r.case_id = %s and r.focus_version_id = %s order by array_position(%s::text[], r.route)",
        (case_id, await _version_id(conn, case_id, version), list(ROUTES)),
    )
    return [
        RouteRun(
            route=r[0],
            status=r[1],
            considered=r[2],
            raised=r[3],
            not_covered=r[4],
            started_at=r[5],
            finished_at=r[6],
            rules_changed=r[7],
        )
        for r in await cur.fetchall()
    ]


async def scoring_status(conn: AsyncConnection, case_id: uuid.UUID) -> ScoringStatus:
    """Where the sorting of the case's records stands, by its newest run: `none` (no confirmed focus), `scoring` (a
    scoring job is waiting, running or paused), `failed` (the newest job failed), `ready` (the current version has
    scores and its sort finished) or `idle` (confirmed, nothing under way, no scores). A sort under way or failed is
    never `ready`, even when an earlier run left scores. A version that froze its routes is `ready` only once each has
    a run record, whatever its status: a route that failed is stated, it does not lock the piles. One that froze the AI
    read waits while that job is under way; a read job that failed is never a failed sort, because the sort recorded the
    search as not covered before it queued the job. The reader shows page order for all but `ready`, and for `scoring`
    while `sorting_again` is true. What must not rest on an order about to change (the final check, the spot check)
    asks for `ready` alone."""
    found = await current_focus_version(conn, case_id)
    if found is None:
        return "none"
    if (stopped := await _unfinished(conn, case_id, SCORE_FOCUS)) is not None:
        return stopped
    if not await _has_scores(conn, found):
        return "idle"
    settings = await version_settings(conn, case_id, found.version)
    if settings is None or settings.rule_set == 1:  # sorted before routes were recorded: none to wait for
        return "ready"
    if "ai_read" in settings.routes and await _unfinished(conn, case_id, READ_FOCUS) == "scoring":
        return "scoring"
    return "ready" if routes_settled(settings.routes, await route_runs(conn, case_id, found.version)) else "idle"


async def sorting_again(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the sort under way is a further one of the current version, so that the order the last finished sort
    left still stands and may be shown as being updated (`entry_bands`, `core_entries` and `entry_raises` read it). A
    sort stores its whole order in one transaction, so what is stored is always the order of a finished sort.

    True only while `scoring_status` is `scoring`. False for the first sort of a version, whatever an earlier version
    left, and until the first AI read of the version has ended (that read is part of its first sort); for a sort that
    failed; and for someone who cannot see the case's content. False as well when a new version is confirmed while this
    looks: a job does not say its version, so the sort seen under way may be the new one's first."""
    found = await current_focus_version(conn, case_id)
    if found is None or await scoring_status(conn, case_id) != "scoring" or not await _has_scores(conn, found):
        return False
    if not await _was_finished(conn, found):
        return False
    latest = await current_focus_version(conn, case_id)
    return latest is not None and latest.id == found.id


async def _was_finished(conn: AsyncConnection, version: FocusVersion) -> bool:
    """Whether the stored order of this version is that of a sort that ended, its first AI read included."""
    settings = await version_settings(conn, version.case_id, version.version)
    if settings is None or settings.rule_set == 1:
        return True
    if not routes_settled(settings.routes, await route_runs(conn, version.case_id, version.version)):
        return False
    return "ai_read" not in settings.routes or await _finished_before_the_read(conn, version)


async def _has_scores(conn: AsyncConnection, version: FocusVersion) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.entry_focus_scores where case_id = %s and focus_version_id = %s)",
        (version.case_id, version.id),
    )
    row = await cur.fetchone()
    return row is not None and bool(row[0])


async def _finished_before_the_read(conn: AsyncConnection, version: FocusVersion) -> bool:
    """True when no AI read is under way, or when a sort or a read of this version had ended before it was queued. The
    sort that queues a read ends after it, so it does not count by itself."""
    cur = await conn.execute(
        "with reading as (select min(created_at) as since from app.jobs"
        "  where case_id = %(case)s and kind = %(read)s and status in ('queued', 'running', 'paused'))"
        " select since is null or exists (select 1 from app.jobs j where j.case_id = %(case)s"
        "  and (j.kind = %(sort)s and j.status = 'done' or j.kind = %(read)s and j.status in ('done', 'failed'))"
        "  and j.started_at >= %(confirmed)s and j.finished_at < since) from reading",
        {"case": version.case_id, "read": READ_FOCUS, "sort": SCORE_FOCUS, "confirmed": version.confirmed_at},
    )
    row = await cur.fetchone()
    return row is not None and bool(row[0])


async def _unfinished(conn: AsyncConnection, case_id: uuid.UUID, kind: str) -> Literal["scoring", "failed"] | None:
    """`scoring` while a job of this kind waits, runs or is paused, `failed` when the newest one failed, else None."""
    cur = await conn.execute(
        "select coalesce(bool_or(status in ('queued', 'running', 'paused')), false),"
        " (array_agg(status order by created_at desc, id))[1] from app.jobs where case_id = %s and kind = %s",
        (case_id, kind),
    )
    row = await cur.fetchone()
    assert row is not None
    under_way, newest = row
    return "scoring" if under_way else "failed" if newest == "failed" else None


LEVELS = 5  # the pack lists this many (seventh review C.1); the last is where an entry with no evidence goes


@dataclass(frozen=True)
class Evidence:
    """One thing that was found about an entry, in the closed keys the pack's levels match on."""

    route: str | None = None
    strength: str | None = None
    grade: str | None = None


def priority_level(evidence: Iterable[Evidence], levels: Sequence[Sequence[dict[str, str]]]) -> int:
    """The first level (1 first) that lists any of `evidence`; `LEVELS` when none does. A matcher matches when every
    key it names has that value."""
    found = list(evidence)
    for number, matchers in enumerate(levels, start=1):
        if any(all(getattr(e, key) == value for key, value in m.items()) for m in matchers for e in found):
            return number
    return LEVELS


@dataclass(frozen=True)
class Assessment:
    """The latest screening answer about one entry in one version: how it went and, when read, the grade, the pack's
    reason key, the words it rests on (ids only) and the run that gave it. Show none of it before the read (rule 3)."""

    status: str
    grade: str | None
    reason_key: str | None
    word_ids: tuple[str, ...]
    run_id: uuid.UUID


async def term_strengths(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """The strength of each of the case's terms, by term id."""
    cur = await conn.execute("select id, strength from app.focus_terms where case_id = %s", (case_id,))
    return {row[0]: row[1] for row in await cur.fetchall()}


async def entry_assessments(
    conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None
) -> dict[uuid.UUID, Assessment]:
    """The latest screening answer about each entry of `version` (default: the current one). {} when there is none or
    the caller cannot see the case's content."""
    cur = await conn.execute(
        "select distinct on (r.entry_id) r.entry_id, r.status, r.grade, r.reason_key, r.word_ids, r.run_id"
        " from app.focus_run_results r join app.focus_runs f on f.id = r.run_id"
        " where r.case_id = %s and f.focus_version_id = %s order by r.entry_id, r.seq desc",
        (case_id, await _version_id(conn, case_id, version)),
    )
    return {r[0]: Assessment(r[1], r[2], r[3], tuple(r[4]), r[5]) for r in await cur.fetchall()}


async def entry_priorities(
    conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None
) -> dict[uuid.UUID, int]:
    """The level of every entry of `version` (default: the current one) that has any evidence: a search's raise (a word
    at the strength of its term) or the latest screening grade. An entry not listed is on `LEVELS`. The level is all
    a caller may show before the page is read; it says nothing of what put the entry there."""
    pack = await _pack_for_case(conn, case_id)
    levels = () if pack is None else pack.focus_priority_levels()
    strengths = await term_strengths(conn, case_id)
    evidence: dict[uuid.UUID, list[Evidence]] = {}
    for found in await entry_raises(conn, case_id, version):
        strength = strengths.get(found.term_id) if found.term_id else None
        evidence.setdefault(found.entry_id, []).append(Evidence(route=found.route, strength=strength))
    for entry_id, answer in (await entry_assessments(conn, case_id, version)).items():
        if answer.grade is not None:
            evidence.setdefault(entry_id, []).append(Evidence(grade=answer.grade))
    return {entry_id: priority_level(found, levels) for entry_id, found in evidence.items()}


class ScreeningResult(BaseModel):
    """One answer of the AI screening (`focus_run_results`). `run_finished`: its run has a `run_finished` event.
    `version_current`: it was about the focus version confirmed last. `words_current`: the words it was about have not
    been superseded. Content: grades of the screening."""

    seq: int
    run_id: uuid.UUID
    run_finished: bool
    version_current: bool
    entry_id: uuid.UUID
    page_id: uuid.UUID
    status: str
    grade: str | None
    words_current: bool
    issue_grades: tuple[tuple[uuid.UUID, str], ...] = ()  # the grade for each issue asked about


async def screening_results(conn: AsyncConnection, case_id: uuid.UUID) -> list[ScreeningResult]:
    """Every answer the screening has given for the case, oldest first, under any focus version. A later answer about
    an entry replaces an earlier one; nothing is changed or removed."""
    cur = await conn.execute(
        "select a.seq, a.run_id,"
        " exists (select 1 from app.focus_run_events e where e.run_id = a.run_id and e.kind = 'run_finished'),"
        " r.focus_version_id = (select v.id from app.focus_versions v where v.case_id = a.case_id"
        " order by v.version desc limit 1),"
        " a.entry_id, a.page_id, a.status, a.grade,"
        " coalesce((select v.superseded_at is null from app.page_text_versions v where v.id = a.text_version_id),"
        " false),"
        " coalesce((select jsonb_agg(jsonb_build_array(i ->> 'issue_id', i ->> 'grade'))"
        " from jsonb_array_elements(a.issue_results) i), '[]'::jsonb)"
        " from app.focus_run_results a join app.focus_runs r on r.id = a.run_id and r.case_id = a.case_id"
        " where a.case_id = %s order by a.seq",
        (case_id,),
    )
    names = list(ScreeningResult.model_fields)
    return [ScreeningResult(**dict(zip(names, row, strict=True))) for row in await cur.fetchall()]
