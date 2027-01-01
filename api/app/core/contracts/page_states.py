"""Page states, processing revisions and the lane results both the reader and the report build on (ADR 0049, 0050).

Every function runs on the caller's connection, so row-level security applies, and inside the caller's
transaction. Whoever changes a case's facts calls `record_revision` in the same transaction, and whoever adds or
supersedes regions calls `record_region_changes`; `resolve_fact` and `advance_pages` / `advance_page` record their own.

Lock order: the revision lock comes before any page, region or fact row lock. A person's request takes its own
case's (`current_revision(..., for_write=True)`, `resolve_fact`). A job takes that of every live case on its bundle,
in id order (`lock_bundle_revisions`); the recording functions, `advance_pages` and a job's page update or fact
write on a case processed progressively do it by themselves. A job that locks a page (`for share`) or changes
regions before any of those calls it first.

A revision's `number` is what is compared. Its `hash` is for the audit trail and is one of two kinds:
- full manifest (`record_revision`): sha256 of every page state, fact version and live region of the case.
- chained (a page move or region change): sha256 of the previous hash and one line for each move or region, so it
  costs the same on a large bundle. It does not describe the whole case; the next full hash does.

States, ids, word ids and codes only: never page text (rule 6).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Literal, NamedTuple

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict

from app.core.config import pipeline_progressive_ready

PageStateName = Literal["cut", "words_available", "extracted", "checked", "failed"]
FailureReason = Literal["ocr_failed", "extraction_failed"]
ProcessingState = Literal[
    "uploading", "security_check", "pages_available", "reading", "extracting", "checking", "ready", "attention_needed"
]
RegionReason = Literal["no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"]
ResolutionItem = Literal["incomplete", "conflict", "possible_duplicate", "late"]


class PageState(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_id: uuid.UUID
    page_no: int
    state: PageStateName
    reason: FailureReason | None  # for support and the report's checks, never shown to the expert (ADR 0050)
    changed_at: datetime


class PageRegion(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    page_id: uuid.UUID
    word_ids: list[str]
    reason: RegionReason
    created_at: datetime


class PageMove(NamedTuple):
    page_id: uuid.UUID
    to: PageStateName
    reason: FailureReason | None = None


class ProcessingRevision(BaseModel):
    """`number` is what is compared; `hash` is for the audit trail. Number 0: nothing recorded yet."""

    model_config = ConfigDict(frozen=True)

    case_id: uuid.UUID
    number: int
    hash: str


_LOCK_KEY = "hashtextextended('processing_revision:' || %s::text, 0)"

# One line for each page state, fact version and live region of the case, in a fixed order.
_MANIFEST = """
with pages as (
  select p.id, p.state from app.pages p
   where p.bundle_id = (select bundle_id from app.cases where id = %(case)s)
)
select line from (
  select 'p:' || id::text || ':' || state as line from pages
  union all
  select 'f:' || f.id::text || ':' || f.version::text from app.facts f where f.case_id = %(case)s
  union all
  select 'r:' || r.id::text from app.page_regions r join pages on pages.id = r.page_id where r.superseded_at is null
) m order by line
"""


async def lock_bundle_revisions(conn: AsyncConnection) -> None:
    """Worker only: the revision lock of every live case on the job's bundle, in id order, until the transaction
    ends."""
    await conn.execute("select app.lock_bundle_revisions()")


async def lock_if_progressive(conn: AsyncConnection) -> None:
    """`lock_bundle_revisions` when the job's case is processed progressively; otherwise no lock."""
    await conn.execute(
        "select app.lock_bundle_revisions() from app.cases"
        " where id = app.current_job_case_id() and processing_state is not null"
    )


async def _lock_for_write(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    cur = await conn.execute("select current_user = 'app_worker'")
    if (await cur.fetchone() or (False,))[0]:
        await lock_bundle_revisions(conn)
    await conn.execute(f"select pg_advisory_xact_lock({_LOCK_KEY})", (case_id,))  # noqa: S608


async def current_revision(
    conn: AsyncConnection, case_id: uuid.UUID, lock: bool = False, for_write: bool = False
) -> ProcessingRevision:
    """The case's latest revision. With `lock` (shared, for signing), no new one can be recorded until the
    transaction ends. A caller that will go on to record one passes `for_write` (exclusive) instead: two holders of
    the shared lock that both record would deadlock."""
    if for_write:
        await _lock_for_write(conn, case_id)
    elif lock:
        await conn.execute(f"select pg_advisory_xact_lock_shared({_LOCK_KEY})", (case_id,))  # noqa: S608
    cur = await conn.execute(
        "select number, hash from app.processing_revisions where case_id = %s order by number desc limit 1", (case_id,)
    )
    row = await cur.fetchone()
    number, digest = (int(row[0]), str(row[1])) if row else (0, "")
    return ProcessingRevision(case_id=case_id, number=number, hash=digest)


async def record_revision(conn: AsyncConnection, case_id: uuid.UUID) -> ProcessingRevision:
    """The next revision of the case, numbered under a lock held until the transaction ends."""
    await _lock_for_write(conn, case_id)
    cur = await conn.execute(_MANIFEST, {"case": case_id})
    digest = hashlib.sha256("\n".join(str(r[0]) for r in await cur.fetchall()).encode()).hexdigest()
    number = (await current_revision(conn, case_id)).number + 1
    await conn.execute(
        "insert into app.processing_revisions (case_id, number, hash) values (%s, %s, %s)", (case_id, number, digest)
    )
    return ProcessingRevision(case_id=case_id, number=number, hash=digest)


async def advance_pages(conn: AsyncConnection, moves: list[PageMove]) -> None:
    """Move pages (state-machines.md "Page"; the database refuses any other move) and record the whole batch as one
    chained revision of each case that reads the bundle. Worker only. Raises LookupError for a page the caller
    cannot see."""
    if not moves:
        return
    await lock_bundle_revisions(conn)
    for page_id, to, reason in moves:
        cur = await conn.execute(
            "update app.pages set state = %s, state_reason = %s where id = %s", (to, reason, page_id)
        )
        if cur.rowcount == 0:
            raise LookupError("no such page")
    await conn.execute("select app.record_page_moves(%s::uuid[])", ([m.page_id for m in moves],))


async def advance_page(
    conn: AsyncConnection, page_id: uuid.UUID, to: PageStateName, reason: FailureReason | None = None
) -> None:
    """`advance_pages` for one page."""
    await advance_pages(conn, [PageMove(page_id, to, reason)])


async def record_region_changes(conn: AsyncConnection, region_ids: list[uuid.UUID]) -> None:
    """Record regions just added or superseded as one chained revision of each case that reads the bundle.
    Worker only."""
    if region_ids:
        await conn.execute("select app.record_region_changes(%s::uuid[])", (region_ids,))


async def set_processing_state(conn: AsyncConnection, case_id: uuid.UUID, state: ProcessingState) -> None:
    """The case's internal progress. Never its status. Setting it also turns on the "late" rule for the case."""
    cur = await conn.execute(
        "update app.cases set processing_state = %s where id = %s and processing_state is distinct from %s",
        (state, case_id, state),
    )
    if cur.rowcount == 0:
        seen = await conn.execute("select 1 from app.cases where id = %s and processing_state = %s", (case_id, state))
        if await seen.fetchone() is None:
            raise LookupError("no such case")


async def is_progressive(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the progressive checks apply to this case: the flag is on and the case has been processed
    progressively. Otherwise everything behaves exactly as with the flag off."""
    if not pipeline_progressive_ready():
        return False
    cur = await conn.execute("select processing_state is not null from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def page_states(conn: AsyncConnection, case_id: uuid.UUID) -> list[PageState]:
    """Every page of the case's bundle in page order: nothing is hidden."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.state, p.state_reason, p.state_changed_at from app.pages p"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        (case_id,),
    )
    return [
        PageState(page_id=i, page_no=n, state=s, reason=r, changed_at=at) for i, n, s, r, at in await cur.fetchall()
    ]


async def page_regions(conn: AsyncConnection, page_id: uuid.UUID) -> list[PageRegion]:
    """The page's unresolved regions. A hint about what the page holds: serve it only behind blind read."""
    cur = await conn.execute(
        "select id, word_ids, reason, created_at from app.page_regions"
        " where page_id = %s and superseded_at is null order by created_at, id",
        (page_id,),
    )
    return [
        PageRegion(id=i, page_id=page_id, word_ids=w, reason=r, created_at=at) for i, w, r, at in await cur.fetchall()
    ]


async def page_regions_for(conn: AsyncConnection, page_ids: list[uuid.UUID]) -> list[PageRegion]:
    """`page_regions` for many pages in one query: the unresolved regions of all of `page_ids`."""
    cur = await conn.execute(
        "select id, page_id, word_ids, reason, created_at from app.page_regions"
        " where page_id = any(%s) and superseded_at is null order by created_at, id",
        (page_ids,),
    )
    return [PageRegion(id=i, page_id=p, word_ids=w, reason=r, created_at=at) for i, p, w, r, at in await cur.fetchall()]


async def resolve_fact(conn: AsyncConnection, fact_id: uuid.UUID, item: ResolutionItem) -> bool:
    """Clear one entry of `facts.needs_resolution`. Write the event that settles it first, in the same
    transaction: the database refuses (AV409) unless `app.fact_resolution_settled(fact, item)` says it is there.
    False when the fact does not carry the item (or the caller cannot change it)."""
    seen = await conn.execute("select case_id from app.facts where id = %s", (fact_id,))
    found = await seen.fetchone()
    if found is None:
        return False
    await current_revision(conn, found[0], for_write=True)
    cur = await conn.execute(
        "update app.facts set needs_resolution = array_remove(needs_resolution, %s)"
        " where id = %s and %s = any(needs_resolution) returning case_id",
        (item, fact_id, item),
    )
    row = await cur.fetchone()
    if row is None:
        return False
    await record_revision(conn, row[0])
    return True
