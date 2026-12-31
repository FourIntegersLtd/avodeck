"""`app.report_ai_call_summary(case)` (migration 0620): the AI calls of a case for the methodology appendix.

It is `security definer`, so that access is worked out once and not for each row. It must show each person exactly what
row-level security on `ai_calls` shows them, and nobody a case by naming it in a setting. It is for requests only: the
build's own policy on the table is quick, so the build reads the table.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import psycopg
import pytest

from app.core.contracts.ai_calls import ai_call_summary
from app.core.db import Database
from app.features.report.assemble import ai_tasks_used, methodology
from tests.fixtures.report.world import MODEL, Reads, World, build
from tests.support.db import scope_for
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> World:
    w = build(seed, admin, BOTH[1], Reads())
    for day, task, version in ((3, "T-zz2", "v1"), (1, "T-zz2", "v1"), (5, "T-zz2", "v2"), (2, "T-zz1", "v1")):
        admin.execute(
            "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
            " outcome, at) values (%s, %s, %s, 'zz', %s, 1, 1, 'ok', %s)",
            (w.case, task, MODEL, version, datetime(2026, 3, day, tzinfo=UTC)),
        )
    return w


async def test_each_person_sees_exactly_what_row_level_security_shows_them(
    api_db: Database, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    owner = seed.person()
    seed.membership(world.org, owner, "owner")
    removed = seed.person()
    seed.case_member(world.case, removed, "viewer", added_by=world.expert)
    admin.execute("update app.case_members set removed_at = now() where person_id = %s", (removed,))
    people = (world.expert, world.co_expert, world.assistant, world.viewer, world.outsider, owner, removed)
    seen = []
    for person in people:
        async with api_db.request(scope_for(person)) as conn:
            found = await ai_tasks_used(conn, world.case)
            assert found == await ai_call_summary(conn, world.case)
            seen.append(len(found))
    assert seen[0] == 4
    assert seen[4] == seen[5] == seen[6] == 0


async def test_the_calls_are_grouped_and_in_order(api_db: Database, world: World) -> None:
    async with api_db.request(scope_for(world.expert)) as conn:
        found = await ai_tasks_used(conn, world.case)
    assert [(t.task_id, t.prompt_version, t.calls) for t in found[1:]] == [
        ("T-zz1", "v1", 1),
        ("T-zz2", "v1", 2),
        ("T-zz2", "v2", 1),
    ]
    assert (found[2].first_at.day, found[2].last_at.day) == (1, 3)


async def test_the_screen_and_the_built_report_state_the_same_calls(
    api_db: Database, worker_db: Database, admin_dsn: str, world: World
) -> None:
    """The build reads the table itself, as its own job, or on a connection row-level security does not apply to."""
    async with api_db.request(scope_for(world.expert)) as conn:
        shown = await methodology(conn, world.case, None, ai_tasks_used)
    assert len(shown.tasks) == 4
    async with worker_db.job(world.case) as conn:
        assert await methodology(conn, world.case, None) == shown
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as own:
        assert await methodology(own, world.case, None) == shown


async def test_a_request_cannot_pass_for_a_job(api_db: Database, world: World) -> None:
    async with api_db.request(scope_for(world.outsider)) as conn:
        await conn.execute("select set_config('app.job_case_id', %s, true)", (str(world.case),))
        assert await ai_tasks_used(conn, world.case) == []


def test_only_the_apis_role_may_call_it(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select r, has_function_privilege(r, 'app.report_ai_call_summary(uuid)', 'execute')"
        " from unnest(array['app_api', 'app_worker', 'anon', 'authenticated']) r"
    ).fetchall()
    assert dict(rows) == {"app_api": True, "app_worker": False, "anon": False, "authenticated": False}
