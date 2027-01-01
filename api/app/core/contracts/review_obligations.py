"""What the named expert still has to read (focused review, ninth review 2.5 and 4.3). Runs on the caller's
connection, so row-level security applies. Ids, numbers and closed keys only.

Only the pipeline writes `page_source_versions`, `page_text_versions`, `page_review_obligations`, their transfers and
dispositions, and `case_review_ledgers` (one exception: the named expert's `page_removed` disposition). Everyone else
reads them here.

- `ledger_state(conn, case_id)`: whether the case's obligations can be trusted to be complete. An empty list of open
  obligations means "nothing to read" only when it is True.
"""

from __future__ import annotations

import uuid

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
