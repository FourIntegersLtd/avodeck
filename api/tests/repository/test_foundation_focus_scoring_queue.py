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
