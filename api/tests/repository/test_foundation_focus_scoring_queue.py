"""`core/contracts/focus.py` `queue_focus_scoring`: how slice C queues the scoring of a newly confirmed focus
without importing the pipeline slice. It queues `score_focus` on the caller's connection when some slice has
registered that kind, and does nothing (None) when none has."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS, queue_focus_scoring
from app.core.db import Database
from app.core.jobs import JobRegistry
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "owner"})
    return {"expert": expert, "case": seed.case(org, expert)}


async def test_it_queues_the_scoring_job_when_the_kind_is_registered(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    jobs = JobRegistry(split_queues=True)

    @jobs.kind(SCORE_FOCUS)
    async def handler(ctx: object) -> None:  # pragma: no cover - never run here
        return None

    async with api_db.request(scope_for(world["expert"])) as conn:
        job_id = await queue_focus_scoring(conn, world["case"], jobs)
    assert job_id is not None
    row = admin.execute("select kind, case_id from app.jobs where id = %s", (job_id,)).fetchone()
    assert row == (SCORE_FOCUS, world["case"])


async def test_it_does_nothing_when_no_slice_registered_the_kind(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await queue_focus_scoring(conn, world["case"], JobRegistry(split_queues=True)) is None
    count = admin.execute("select count(*) from app.jobs where case_id = %s", (world["case"],)).fetchone()
    assert count == (0,)


async def test_a_reused_job_is_locked_so_a_worker_cannot_claim_it_before_the_confirm_commits(
    api_db: Database, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    """The second confirm reuses the queued job. Until that transaction commits, the worker's claim of the job must
    wait: if it won, the handler would read the old version (the new one is not yet visible) and the new version
    would never be scored."""
    jobs = JobRegistry(split_queues=True)

    @jobs.kind(SCORE_FOCUS)
    async def handler(ctx: object) -> None:  # pragma: no cover - never run here
        return None

    async with api_db.request(scope_for(world["expert"])) as conn:
        first = await queue_focus_scoring(conn, world["case"], jobs)
    claim = "update app.jobs set status = 'running' where id = %s and status = 'queued' returning id"
    worker = Database(worker_dsn, max_size=2)
    await worker.open()
    try:
        async with api_db.request(scope_for(world["expert"])) as conn:
            assert await queue_focus_scoring(conn, world["case"], jobs) == first  # reused, confirm still open
            with pytest.raises(psycopg.errors.LockNotAvailable):
                async with worker.job(world["case"]) as claimer:
                    await claimer.execute("set local lock_timeout = '300ms'")
                    await claimer.execute(claim, (first,))
        async with worker.job(world["case"]) as claimer:  # the confirm has committed: the claim goes through
            cur = await claimer.execute(claim, (first,))
            assert await cur.fetchone() is not None
    finally:
        await worker.close()
