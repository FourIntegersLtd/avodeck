"""What the named expert still has to read (focused review, ninth review 2.5 and 4.3). Runs on the caller's
connection, so row-level security applies. Ids, numbers and closed keys only.

Only the pipeline writes `page_source_versions`, `page_text_versions`, `page_review_obligations`, their transfers and
dispositions, and `case_review_ledgers` (one exception: the named expert's `page_removed` disposition). Everyone else
reads them here.

- `ledger_state(conn, case_id)`: whether the case's obligations can be trusted to be complete. An empty list of open
  obligations means "nothing to read" only when it is True.
- `obligation_history(conn, case_id)`: every obligation with the read that satisfied it, or what became of it.
"""

from __future__ import annotations

import uuid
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


async def ledger_state(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the case is reconciled: it has a ledger row with `reconciled_at`, every page of it was reconciled, and
    no pipeline run has finished since. Anything else, no row included, is False: never when in doubt."""
    cur = await conn.execute(
        "select 1 from app.case_review_ledgers l where l.case_id = %s and l.reconciled_at is not null"
        " and l.pages_reconciled = l.pages_total"
        " and not exists (select 1 from app.jobs j where j.case_id = l.case_id and j.kind = any(%s)"
        " and j.finished_at > l.reconciled_at)",
        (case_id, list(PIPELINE_RUN_KINDS)),
    )
    return await cur.fetchone() is not None


@dataclass(frozen=True)
class ObligationRecord:
    """One obligation and what became of it. `read_at` is the named expert's first counting read of its picture;
    `disposition` is `transferred` or `page_removed`; `moved_to` the pages its copies are on."""

    id: uuid.UUID
    page_id: uuid.UUID
    origin: str
    label_key: str
    issue_id: uuid.UUID | None
    read_at: datetime | None
    disposition: str | None
    disposed_at: datetime | None
    moved_to: tuple[uuid.UUID, ...]


async def obligation_history(conn: AsyncConnection, case_id: uuid.UUID) -> list[ObligationRecord]:
    """Every obligation of the case, oldest first. The read's picture version is looked up through `to_jsonb`, as the
    pipeline does, so that a database without the column counts no read."""
    cur = await conn.execute(
        "select o.id, o.page_id, o.origin, o.label_key, o.issue_id,"
        " (select min(r.at) from app.page_reads r join app.cases c on c.id = r.case_id"
        " and c.named_expert_id = r.person_id where r.case_id = o.case_id and r.page_id = o.page_id"
        " and r.counts_for_citing and to_jsonb(r) ->> 'source_version_id' = o.source_version_id::text),"
        " d.kind, d.at,"
        " array(select n.page_id from app.page_review_obligation_transfers t"
        " join app.page_review_obligations n on n.id = t.to_obligation_id where t.from_obligation_id = o.id)"
        " from app.page_review_obligations o"
        " left join app.page_review_dispositions d on d.obligation_id = o.id"
        " where o.case_id = %s order by o.created_at, o.id",
        (case_id,),
    )
    return [
        ObligationRecord(i, page, origin, label, issue, read_at, kind, at, tuple(moved))
        for i, page, origin, label, issue, read_at, kind, at, moved in await cur.fetchall()
    ]
