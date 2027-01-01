"""What the named expert still has to read (focused review, ninth review 2.5 and 4.3). Runs on the caller's
connection, so row-level security applies. Ids, numbers and closed keys only.

Only the pipeline writes `page_source_versions`, `page_text_versions`, `page_review_obligations`, their transfers and
dispositions, and `case_review_ledgers` (one exception: the named expert's `page_removed` disposition). Everyone else
reads them here.

- `open_obligations(conn, case_id)`: the obligations still open (2.5). One is open while it has no disposition, the
  case's named expert has no read that counts for citing of its source version, and its page is not quarantined. Nobody
  else's read ends one, and a read with no version never does. `OPEN` is that test.
- A quarantine ("not this person's record", or a file not scanned clean) ends nothing, because it can be undone: no
  disposition is written, and the same obligation is open again once it is. `UNENDED` is `OPEN` without that condition,
  for the pipeline to use on the rows it moves, so that a held page's obligations move with it.
- `page_obligations(conn, case_id, page_ids=None)`: every obligation of the current picture of those pages (default:
  every page), satisfied or not, for a screen that says why a page was to be read. Show it only for a page the person
  has read (rule 3).
- `sign_off_counts(conn, case_id)`: pages read that were owed, counted by origin, and the numbers only of the pages
  still open (seventh review C.3). A quarantined page with something never read is in neither.
- `ledger_state(conn, case_id)`: whether the case's obligations can be trusted to be complete. An empty list of open
  obligations means "nothing to read" only when it is True. Ask it before `open_obligations`: asked after, a run that
  ends in between could vouch for a list read before it.
- `obligation_history(conn, case_id)`: every obligation with the read that satisfied it, or what became of it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection

# The jobs after which the pipeline reconciles a case again (`compare_copies`), and the focus sort, which changes what
# is core.
PIPELINE_RUN_KINDS = (
    "process_bundle",
    "process_pages",
    "reprocess_case",
    "retry_unread_pages",
    "extract_entries",
    "score_focus",
)


# Ninth review 2.5, on `app.page_review_obligations o`. The one place "ended" and "open" are defined.
UNENDED = (
    " not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)"
    " and not exists (select 1 from app.page_reads r join app.cases c on c.id = r.case_id"
    " and c.named_expert_id = r.person_id where r.case_id = o.case_id and r.page_id = o.page_id"
    " and r.counts_for_citing and r.source_version_id = o.source_version_id)"
)
_HELD = "exists (select 1 from app.pages q where q.id = o.page_id and q.quarantined)"
OPEN = f"{UNENDED} and not {_HELD}"


@dataclass(frozen=True)
class OpenObligation:
    obligation_id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    source_version_id: uuid.UUID
    origin: str
    label_key: str


async def open_obligations(conn: AsyncConnection, case_id: uuid.UUID) -> list[OpenObligation]:
    """The case's open obligations, in page order."""
    cur = await conn.execute(
        "select o.id, o.page_id, p.bundle_page_no, o.source_version_id, o.origin, o.label_key"  # noqa: S608
        " from app.page_review_obligations o join app.pages p on p.id = o.page_id"
        f" where o.case_id = %s and {OPEN} order by p.bundle_page_no, o.created_at, o.id",
        (case_id,),
    )
    return [OpenObligation(*row) for row in await cur.fetchall()]


async def ledger_state(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the case is reconciled: it has a ledger row with `reconciled_at`, every page of it was reconciled, and
    no pipeline run has finished since. The job that reconciled (`reconciled_job_id`) does so as its last step, so its
    own end comes after and does not count. Anything else, no row included, is False: never when in doubt."""
    cur = await conn.execute(
        "select 1 from app.case_review_ledgers l where l.case_id = %s and l.reconciled_at is not null"
        " and l.pages_reconciled = l.pages_total"
        " and not exists (select 1 from app.jobs j where j.case_id = l.case_id and j.kind = any(%s)"
        " and j.id is distinct from l.reconciled_job_id and j.finished_at > l.reconciled_at)",
        (case_id, list(PIPELINE_RUN_KINDS)),
    )
    return await cur.fetchone() is not None


ORIGINS = ("core", "processing_exception", "ai_positive")


@dataclass(frozen=True)
class PageObligation:
    page_id: uuid.UUID
    entry_id: uuid.UUID | None
    origin: str
    label_key: str


async def page_obligations(
    conn: AsyncConnection, case_id: uuid.UUID, page_ids: Sequence[uuid.UUID] | None = None
) -> list[PageObligation]:
    """The obligations of the current picture of `page_ids` (default: every page), satisfied or not, without those
    disposed of."""
    ids = None if page_ids is None else list(page_ids)
    cur = await conn.execute(
        "select o.page_id, o.entry_id, o.origin, o.label_key from app.page_review_obligations o"
        " join app.page_source_versions s on s.id = o.source_version_id and s.superseded_at is null"
        " where o.case_id = %s and (%s::uuid[] is null or o.page_id = any(%s))"
        " and not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)"
        " order by o.origin, o.created_at, o.id",
        (case_id, ids, ids),
    )
    return [PageObligation(*row) for row in await cur.fetchall()]


@dataclass(frozen=True)
class SignOffCounts:
    read_by_origin: dict[str, int]
    open_pages: tuple[int, ...]


async def sign_off_counts(conn: AsyncConnection, case_id: uuid.UUID) -> SignOffCounts:
    """Pages that were owed and have been read, counted by origin, and the numbers only of the pages still open: a page
    with anything open is in `open_pages` and in no count, so nothing says why it is owed. A quarantined page with
    anything unended is in neither: it is not one to read, and it was not read."""
    cur = await conn.execute(  # one statement: a page that becomes owed between two would be counted as read
        "select o.page_id, p.bundle_page_no, o.origin, s.superseded_at is null and not exists"  # noqa: S608
        f" (select 1 from app.page_review_dispositions d where d.obligation_id = o.id), {UNENDED}, p.quarantined"
        " from app.page_review_obligations o join app.pages p on p.id = o.page_id"
        " join app.page_source_versions s on s.id = o.source_version_id where o.case_id = %s",
        (case_id,),
    )
    rows = await cur.fetchall()
    unread = {page_id for page_id, _, _, _, unended, _ in rows if unended}
    still = {page_id: page_no for page_id, page_no, _, _, unended, held in rows if unended and not held}
    read = {(origin, page_id) for page_id, _, origin, stands, _, _ in rows if stands and page_id not in unread}
    return SignOffCounts({k: sum(origin == k for origin, _ in read) for k in ORIGINS}, tuple(sorted(still.values())))


@dataclass(frozen=True)
class ObligationRecord:
    """One obligation and what became of it. `read_at` is the named expert's first counting read of its picture;
    `disposition` is `transferred` or `page_removed`; `moved_to` the pages its copies are on. `quarantined_at` is when
    its page was quarantined, empty unless it is now."""

    id: uuid.UUID
    page_id: uuid.UUID
    origin: str
    label_key: str
    issue_id: uuid.UUID | None
    read_at: datetime | None
    disposition: str | None
    disposed_at: datetime | None
    moved_to: tuple[uuid.UUID, ...]
    quarantined_at: datetime | None = None


async def obligation_history(conn: AsyncConnection, case_id: uuid.UUID) -> list[ObligationRecord]:
    """Every obligation of the case, oldest first. The read that satisfied it is the one `UNENDED` looks for."""
    cur = await conn.execute(
        "select o.id, o.page_id, o.origin, o.label_key, o.issue_id,"
        " (select min(r.at) from app.page_reads r join app.cases c on c.id = r.case_id"
        " and c.named_expert_id = r.person_id where r.case_id = o.case_id and r.page_id = o.page_id"
        " and r.counts_for_citing and r.source_version_id = o.source_version_id),"
        " d.kind, d.at,"
        " array(select n.page_id from app.page_review_obligation_transfers t"
        " join app.page_review_obligations n on n.id = t.to_obligation_id where t.from_obligation_id = o.id),"
        " (select p.quarantined_at from app.pages p where p.id = o.page_id and p.quarantined)"
        " from app.page_review_obligations o"
        " left join app.page_review_dispositions d on d.obligation_id = o.id"
        " where o.case_id = %s order by o.created_at, o.id",
        (case_id,),
    )
    return [
        ObligationRecord(i, page, origin, label, issue, read_at, kind, at, tuple(moved), held_at)
        for i, page, origin, label, issue, read_at, kind, at, moved, held_at in await cur.fetchall()
    ]
