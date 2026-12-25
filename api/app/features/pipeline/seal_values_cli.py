"""Management command: queue the sealing of older plain fact values, one job for each case (counts only printed).

    poetry run python -m app.features.pipeline.seal_values_cli [CASE_ID ...]

Run once per cell after migration 0241 and this code are deployed everywhere, as the worker role
(`DATABASE_URL_DIRECT`). With no case ids it takes every case still holding a plain value. Safe to run again: a case
with a sealing job waiting, or with nothing left plain, gets no new one. The worker does the sealing with the case's
key; this command never reads a value.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

import psycopg

from app.core import jobs
from app.core.config import ConfigError, database_settings
from app.core.contracts.fact_values import sealing_ready
from app.core.db import Database
from app.features.pipeline.fact_seal import SEAL_FACT_VALUES

_WANTED = (
    "select exists (select 1 from app.facts where case_id = %s and value is not null)"
    " and not exists (select 1 from app.jobs where case_id = %s and kind = %s and status in ('queued', 'running'))"
)


async def queue(database: Database, case_ids: list[uuid.UUID] | None = None) -> list[uuid.UUID]:
    """Queues a job for each of these cases (or every case) that needs one; returns those cases. A case that
    cannot take a job is left for the next run."""
    async with database.anonymous() as conn:
        if not await sealing_ready(conn):
            raise ConfigError("migration 0241 is not applied")
        if case_ids is None:
            cur = await conn.execute("select app.cases_with_plain_fact_values()")
            case_ids = [r[0] for r in await cur.fetchall()]
    queued: list[uuid.UUID] = []
    for case_id in case_ids:
        try:
            async with database.job(case_id) as conn:
                cur = await conn.execute(_WANTED, (case_id, case_id, SEAL_FACT_VALUES))
                row = await cur.fetchone()
                if row and row[0]:
                    await jobs.registry.enqueue(conn, case_id, SEAL_FACT_VALUES)
                    queued.append(case_id)
        except psycopg.Error as exc:
            print(f"case {case_id}: not queued ({exc.sqlstate})")  # noqa: T201 - ids and codes only
    return queued


async def _run(case_ids: list[uuid.UUID] | None) -> int:
    settings = database_settings(None)
    if not settings.url_direct:
        raise ConfigError("DATABASE_URL_DIRECT is not set")
    database = Database(settings.url_direct, max_size=2)
    await database.open()
    try:
        return len(await queue(database, case_ids))
    finally:
        await database.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Queue sealing of older plain fact values. Safe to run again.")
    parser.add_argument("case_ids", nargs="*", type=uuid.UUID, help="cases (default: every case with plain values)")
    args = parser.parse_args(argv)
    queued = asyncio.run(_run(args.case_ids or None))
    print(f"cases queued: {queued}")  # noqa: T201 - counts only
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
