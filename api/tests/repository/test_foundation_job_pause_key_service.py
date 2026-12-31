"""Failure mode F5 for the key service: it comes back by itself like the reading service, so a job it paused is put
back on the queue after a back-off, and ends `failed` with the reason when the back-off runs out. It is never left
`paused` with nothing on the queue and nobody told."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from tests.support.db import scope_for
from tests.support.jobs import isolated_registry, open_worker, run_until_ended
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=6)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("outages", "ends", "code"), [(1, "done", None), (99, "failed", "key_service_unreachable")], ids=["back", "gone"]
)
async def test_a_job_the_key_service_paused_carries_on_or_ends_failed(
    admin: psycopg.Connection,
    api_db: Database,
    worker_db: Database,
    worker_dsn: str,
    seed: Seed,
    outages: int,
    ends: str,
    code: str | None,
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    registry = isolated_registry()
    runs: list[uuid.UUID] = []

    @registry.kind("zz_key_pause")
    async def work(ctx: JobContext) -> None:
        runs.append(ctx.job_id)
        if len(runs) <= outages:
            raise ProcessingPaused("key_service_unreachable")

    async with api_db.request(scope_for(expert)) as conn:
        job = await registry.enqueue(conn, case_id, "zz_key_pause")
    async with open_worker(registry, worker_db, worker_dsn, pause_delays=(0.05, 0.05)) as worker:
        assert await run_until_ended(worker, admin, [job]) == {job: ends}
    assert admin.execute("select error_code from app.jobs where id = %s", (job,)).fetchone() == (code,)
    assert len(runs) == (2 if ends == "done" else 3), "the first run and one for each back-off"
