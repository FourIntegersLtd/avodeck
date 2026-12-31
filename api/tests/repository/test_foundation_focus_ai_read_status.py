"""The AI read of focused review (decision 0048) is a job of its own, after the sort. `scoring_status` waits for it,
and `queue_focus_reading` queues one at a time for a case."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from app.core.jobs import JobRegistry
from tests.repository.test_foundation_focus_route_status import frozen, ran
from tests.repository.test_foundation_focus_status import score, sort_job, status, world  # noqa: F401  (fixture)
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def read_job(admin: psycopg.Connection, seed: Seed, case: uuid.UUID, *path: str) -> uuid.UUID:
    job = seed.job(case, kind=focus.READ_FOCUS)
    for state in path:
        admin.execute("update app.jobs set status = %s where id = %s", (state, job))
    return job


async def test_the_sort_is_not_ready_until_the_ai_read_has_finished(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", "ai_read"))
    score(admin, world, version)
    sort_job(admin, seed, world, "running", "done", age=10)
    for route in ("words", "ai_read"):  # `ai_read` as an earlier sort of the same version left it
        ran(admin, world, version, route)
    assert await status(api_db, world) == "ready"
    job = read_job(admin, seed, world["case"])
    for state in ("queued", "running", "paused", "running"):
        if state != "queued":
            admin.execute("update app.jobs set status = %s where id = %s", (state, job))
        assert await status(api_db, world) == "scoring", state
    admin.execute("update app.jobs set status = 'done' where id = %s", (job,))
    assert await status(api_db, world) == "ready"


async def test_a_read_job_that_died_never_fails_the_sort(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """The sort writes the AI read's run record before it queues the job, so a job that died is stated as a search that
    failed. Only the sort's own job can fail the sort."""
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", "ai_read"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    read_job(admin, seed, world["case"], "running", "failed")
    assert await status(api_db, world) == "idle", "no run record: the sort is offered again"
    ran(admin, world, version, "ai_read", "failed")
    assert await status(api_db, world) == "ready"


async def test_a_version_that_did_not_freeze_the_ai_read_does_not_wait_for_an_old_job(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    read_job(admin, seed, world["case"], "running")
    assert await status(api_db, world) == "ready"


async def test_one_read_waits_per_case_and_one_that_started_does_not_count(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    jobs = JobRegistry(split_queues=True)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.queue_focus_reading(conn, world["case"], jobs) is None, "no slice reads entries yet"

    @jobs.kind(focus.READ_FOCUS, changes_case=False)
    async def handler(ctx: object) -> None:  # pragma: no cover - never run here
        return None

    async def queue() -> uuid.UUID | None:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await focus.queue_focus_reading(conn, world["case"], jobs)

    first = await queue()
    assert first is not None and await queue() == first
    admin.execute("update app.jobs set status = 'running' where id = %s", (first,))
    assert await queue() != first
