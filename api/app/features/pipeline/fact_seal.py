"""Sealing the fact values stored before `facts.value` was sealed: the `seal_fact_values` job, one case at a time.

Each batch is its own short transaction that takes only rows still plain, locked, and moves the value to
`value_sealed` under the case's key. Nothing else about the fact changes (no new version, no row in the check log;
0242), so it may stop anywhere, run again, and run while the case is being used. Counts only are logged.
"""

from __future__ import annotations

import logging
import uuid

from psycopg import AsyncConnection

from app.core import jobs
from app.core.contracts.fact_values import seal_value, sealing_ready
from app.core.crypto import CaseCrypto
from app.features.pipeline.wiring import current

SEAL_FACT_VALUES = "seal_fact_values"
BATCH = 200

logger = logging.getLogger("app.pipeline")


async def seal_batch(conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, *, limit: int = BATCH) -> int:
    """Seals up to `limit` of the case's plain values; returns how many."""
    if not await sealing_ready(conn):
        return 0
    cur = await conn.execute(
        "select id, value from app.facts where case_id = %s and value is not null order by id limit %s"
        " for no key update",
        (case_id, limit),
    )
    rows = await cur.fetchall()
    for fact_id, value in rows:
        sealed = await seal_value(conn, crypto, case_id, fact_id, value)
        await conn.execute("update app.facts set value = null, value_sealed = %s where id = %s", (sealed, fact_id))
    return len(rows)


@jobs.registry.kind(SEAL_FACT_VALUES, interactive=False, changes_case=False)
async def seal_fact_values(ctx: jobs.JobContext) -> None:
    crypto = current().crypto
    total = 0
    while True:
        async with ctx.transaction() as conn:
            sealed = await seal_batch(conn, crypto, ctx.case_id)
        total += sealed
        if not sealed:
            break
    logger.info("fact values sealed job=%s case=%s count=%s", ctx.job_id, ctx.case_id, total)
