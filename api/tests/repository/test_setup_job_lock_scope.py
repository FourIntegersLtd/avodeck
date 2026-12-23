"""Reading a letter takes its own case lock, so its questions appear while the bundle is still being prepared (U-050).

`extract_questions` writes the questions, assumptions, issues and instruction versions, which no job under the case
lock writes. Two readings of one case still run one at a time."""

from __future__ import annotations

import uuid

import psycopg
import pytest

import app.features.setup.jobs  # noqa: F401  (registers the slice's job kinds)
from app.core.db import Database
from app.core.jobs import registry
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_reading_a_letter_does_not_wait_behind_the_bundle(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert)

    async with api_db.request(scope_for(expert)) as conn:
        jobs = [await registry.enqueue(conn, case, kind) for kind in ("extract_questions", "extract_questions")]

    locks = [
        admin.execute(
            "select lock from procrastinate.procrastinate_jobs where args ->> 'job_id' = %s", (str(job),)
        ).fetchone()
        for job in jobs
    ]
    assert locks == [(f"case:{case}:letter",)] * 2, "two readings share one lock, apart from the case's"
