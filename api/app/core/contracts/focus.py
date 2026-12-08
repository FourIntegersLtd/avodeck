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
- `focus_issues(conn, case_id, version=None)`: the issues the expert confirmed in a version, in number order.
- `spot_check_intended(conn, case_id)`: how many entries that spot check is meant to cover (the sample size
  `SPOT_CHECK_SAMPLE_SIZE`, or the whole not-matched pile when smaller, pages set aside counted): more than the
  outcome's `drawn` when pages set aside left too few to draw.
- `spot_check_outcome(conn, case_id)`: the current version's spot check, as the report states it: done or not,
  how many entries were drawn and how many were marked relevant and not relevant. Read from the one
  `focus_spot_checks` row of (case, current version). Done means that row exists and every drawn entry has an answer
  (a draw of no entries, from an empty not-matched pile, is done). Not done when the case has no confirmed version or
  no row yet (the sorting is not finished).

- `entry_bands(conn, case_id, version=None)`: the piles (match, possible, always, unreadable, none) of a version with
  counts and each scored entry's matched word ids; `scoring_status(conn, case_id)`: whether the sorting is ready.
  Slice A writes the scores; the reader reads them here and never imports pipeline code.

They run on the caller's connection under row-level security: someone who cannot see the case's content gets
None, False and []. The words are the case's own, so nothing here is logged.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict

from app.core import packs
from app.core.jobs import JobRegistry, registry

SCORE_FOCUS = "score_focus"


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
    if SCORE_FOCUS not in jobs.kinds:
        return None
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{SCORE_FOCUS}:{case_id}",))
    cur = await conn.execute("select app.lock_queued_job(%s, %s)", (case_id, SCORE_FOCUS))
    waiting = await cur.fetchone()
    if waiting is not None and waiting[0] is not None:
        return uuid.UUID(str(waiting[0]))
    return await jobs.enqueue(conn, case_id, SCORE_FOCUS)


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
    words, and for a topic the pack no longer has)."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    issue_id: uuid.UUID
    term: str
    topic_key: str | None = None
    abbreviations: tuple[str, ...] = ()
    fact_kinds: tuple[str, ...] = ()
    origin: str | None = None


class FocusIssue(BaseModel):
    """An issue as confirmed in a version: its number in the instruction letter's order and the letter's words."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    number: int
    text: str


SPOT_CHECK_SAMPLE_SIZE = 5  # entries drawn from the not-matched pile (slice B draws; the report states a short draw)


class SpotCheckOutcome(BaseModel):
    """The spot check of the records that did not match the issues, for the current focus version."""

    model_config = ConfigDict(frozen=True)

    done: bool
    drawn: int = 0
    relevant: int = 0
    not_relevant: int = 0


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
    raw = row[0].get("index_date")
    if not isinstance(raw, str) or len(raw) != 10:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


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
    if current is None:
        return SpotCheckOutcome(done=False)
    cur = await conn.execute(
        "select cardinality(entry_ids), count(*) filter (where a.value = 'relevant'),"
        " count(*) filter (where a.value = 'not_relevant')"
        " from app.focus_spot_checks c left join lateral jsonb_each_text(c.answers) a on true"
        " where c.case_id = %s and c.focus_version_id = %s group by c.id",
        (case_id, current.id),
    )
    row = await cur.fetchone()
    if row is None:
        return SpotCheckOutcome(done=False)
    drawn, relevant, not_relevant = int(row[0]), int(row[1]), int(row[2])
    return SpotCheckOutcome(
        done=relevant + not_relevant == drawn, drawn=drawn, relevant=relevant, not_relevant=not_relevant
    )


async def spot_check_intended(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """How many entries the current version's spot check is meant to cover: the sample size, or the whole not-matched
    pile when it is smaller. The pile here counts entries on pages set aside (the piles a reader sees leave those
    out), so an outcome whose `drawn` is below this number is a check smaller than intended. 0 with no version."""
    current = await current_focus_version(conn, case_id)
    if current is None:
        return 0
    cur = await conn.execute(
        "select count(*) from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id"
        " where s.case_id = %s and s.focus_version_id = %s and s.band = 'none'",
        (case_id, current.id),
    )
    row = await cur.fetchone()
    return min(SPOT_CHECK_SAMPLE_SIZE, int(row[0]) if row else 0)


async def _topics_for_case(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """The case's pack topics by key; none if the case cannot be seen or its packs are not loaded."""
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    case = await cur.fetchone()
    if case is None:
        return {}
    try:
        pack = packs.default_library().combine(str(case[0]), str(case[1]), str(case[2]))
    except packs.PackError:
        return {}
    return {str(t["key"]): t for t in pack.focus_topics()}


BANDS = ("match", "possible", "always", "unreadable", "none")
SCORE_FOCUS = "score_focus"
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
    """The piles of one focus version: a count for each band (zero when empty) and every scored entry in page order.
    `version` is None when the case has no such version."""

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
        " where s.case_id = %s and s.focus_version_id = %s and not p.quarantined order by p.bundle_page_no, e.first_n",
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


async def scoring_status(conn: AsyncConnection, case_id: uuid.UUID) -> ScoringStatus:
    """Where the sorting of the case's records stands: `none` (no confirmed focus), `ready` (the current version has
    scores), `scoring` (the scoring job is waiting, running or paused), `failed` (the newest job failed and the version
    has no scores) or `idle` (confirmed, nothing queued, no scores). The reader shows page order for all but `ready`."""
    found = await current_focus_version(conn, case_id)
    if found is None:
        return "none"
    cur = await conn.execute(
        "select exists (select 1 from app.entry_focus_scores where case_id = %s and focus_version_id = %s)",
        (case_id, found.id),
    )
    scored = await cur.fetchone()
    if scored is not None and scored[0]:
        return "ready"
    cur = await conn.execute(
        "select status from app.jobs where case_id = %s and kind = %s order by created_at desc limit 1",
        (case_id, SCORE_FOCUS),
    )
    job = await cur.fetchone()
    if job is not None and job[0] in ("queued", "running", "paused"):
        return "scoring"
    return "failed" if job is not None and job[0] == "failed" else "idle"
