"""`queue_focus_scoring` (core/contracts/focus.py) is what the setup slice calls when the expert confirms a focus.

It queues the scoring job safely on its own: one waiting job per case (a second confirm before the job starts
returns the same job), and a new job once the earlier one has started, since that one may have read an older
version. Callers gate it on the `focus_filter` flag: the confirm route answers 404 while it is off, and the pipeline
entry point `enqueue_focus_scoring` queues nothing.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS, queue_focus_scoring
from app.core.db import Database
from app.core.jobs import JobRegistry
from app.features.pipeline.focus_job import enqueue_focus_scoring
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "owner"})
    return {"expert": expert, "case": seed.case(org, expert)}


@pytest.fixture
def jobs() -> JobRegistry:
    found = JobRegistry(split_queues=True)

    @found.kind(SCORE_FOCUS)
    async def handler(ctx: object) -> None:  # pragma: no cover - never run here
        return None

    return found


def count_jobs(admin: psycopg.Connection, case: uuid.UUID) -> int:
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = %s", (case, SCORE_FOCUS)
    ).fetchone()
    assert row is not None
    return int(row[0])


async def test_confirming_twice_before_the_job_starts_queues_one_job(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID], jobs: JobRegistry
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        first = await queue_focus_scoring(conn, world["case"], jobs)
    async with api_db.request(scope_for(world["expert"])) as conn:
        second = await queue_focus_scoring(conn, world["case"], jobs)
    assert first is not None and first == second
    assert count_jobs(admin, world["case"]) == 1


async def test_nothing_is_queued_through_the_pipeline_entry_point_while_the_flag_is_off(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await enqueue_focus_scoring(conn, world["case"], uuid.uuid4()) is None
    assert count_jobs(admin, world["case"]) == 0


async def test_a_confirm_after_the_first_job_has_started_queues_a_new_one(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID], jobs: JobRegistry
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        first = await queue_focus_scoring(conn, world["case"], jobs)
    admin.execute("update app.jobs set status = 'running' where id = %s", (first,))
    async with api_db.request(scope_for(world["expert"])) as conn:
        second = await queue_focus_scoring(conn, world["case"], jobs)
    assert second is not None and second != first
    assert count_jobs(admin, world["case"]) == 2
