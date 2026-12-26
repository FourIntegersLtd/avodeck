"""Sealing the fact values stored before `facts.value` was sealed: the `seal_fact_values` job, one case at a time.

Each batch is its own short transaction that takes only rows still plain, locked, and moves the value to
`value_sealed` under the case's key. Nothing else about the fact changes (no new version, no row in the check log;
0242), so it may stop anywhere, run again, and run while the case is being used. Counts only are logged.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from psycopg import AsyncConnection

from app.core import jobs
from app.core.contracts.fact_values import open_value, seal_value, sealing_ready
from app.core.crypto import CaseCrypto, CryptoError
from app.features.pipeline.wiring import current

SEAL_FACT_VALUES = "seal_fact_values"
BATCH = 200
HELD_TRIES = 10

logger = logging.getLogger("app.pipeline")


class SealProofFailed(RuntimeError):
    """Some sealed copies did not open back to their plain value; those rows were left as they were."""


async def seal_batch(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    *,
    limit: int = BATCH,
    failed: set[uuid.UUID] | None = None,
) -> int:
    """Seals up to `limit` of the case's plain values; returns how many. A fact someone holds is left for later, so
    this never waits for a row while holding others and cannot deadlock with the case being used. The plain value is
    let go only once the sealed copy has been opened and found equal; a row that fails that is left as it was and
    added to `failed` (which is also skipped)."""
    if not await sealing_ready(conn):
        return 0
    failed = set() if failed is None else failed
    cur = await conn.execute(
        "select id, value from app.facts where case_id = %s and value is not null and id <> all(%s::uuid[])"
        " order by id limit %s for no key update skip locked",
        (case_id, list(failed), limit),
    )
    done = 0
    for fact_id, value in await cur.fetchall():
        sealed = await seal_value(conn, crypto, case_id, fact_id, value)
        try:
            opened = await open_value(conn, crypto, case_id, fact_id, None, sealed)
        except CryptoError:
            opened = None
        if opened != value:
            failed.add(fact_id)
            logger.error("fact value left plain: the sealed copy did not open back case=%s fact=%s", case_id, fact_id)
            continue
        await conn.execute("update app.facts set value = null, value_sealed = %s where id = %s", (sealed, fact_id))
        done += 1
    return done


@jobs.registry.kind(SEAL_FACT_VALUES, interactive=False, changes_case=False)
async def seal_fact_values(ctx: jobs.JobContext) -> None:
    crypto = current().crypto
    total, held = 0, 0
    failed: set[uuid.UUID] = set()
    while held < HELD_TRIES:
        async with ctx.transaction() as conn:
            sealed = await seal_batch(conn, crypto, ctx.case_id, failed=failed)
            cur = await conn.execute(
                "select exists (select 1 from app.facts where case_id = %s and value is not null"
                " and id <> all(%s::uuid[]))",
                (ctx.case_id, list(failed)),
            )
            row = await cur.fetchone()
        total += sealed
        if not (row and row[0]):
            break
        if not sealed:  # every fact left is held by someone: give them a moment (the command takes up the rest)
            held += 1
            await asyncio.sleep(1)
    logger.info("fact values sealed job=%s case=%s count=%s failed=%s", ctx.job_id, ctx.case_id, total, len(failed))
    if failed:
        raise SealProofFailed(f"{len(failed)} fact values did not open back")
