"""`app.report_opened_page_ids(case, person)` (migration 0621): the pages a person opened, for "What I reviewed".

It is `security definer`, so that access is worked out once and not for each page. It must give each person exactly
what row-level security on `page_pictures_served` gives them, and is for requests only: the worker's own policy on the
table is quick, so a build reads the table.
"""

from __future__ import annotations

import psycopg
import pytest

from app.core.contracts.reading import served_page_ids
from app.core.db import Database
from app.features.report.assemble import opened_page_ids
from tests.fixtures.report.focus import serve_page
from tests.fixtures.report.world import Reads, World, build
from tests.support.db import scope_for
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> World:
    w = build(seed, admin, BOTH[1], Reads())
    for page, people in zip(w.pages, ((w.expert, w.viewer), (w.expert, w.outsider), (w.assistant,)), strict=True):
        for person in people:
            serve_page(admin, page, person)
    return w


async def test_each_person_gets_exactly_what_row_level_security_gives_them(
    api_db: Database, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    other = seed.case(seed.org(kind="team", members={world.expert: "owner"}), world.expert)
    serve_page(admin, seed.page(other, seed.document(other), 1), world.expert)
    removed = seed.person()
    seed.case_member(world.case, removed, "viewer", added_by=world.expert)
    serve_page(admin, world.pages[0], removed)
    admin.execute("update app.case_members set removed_at = now() where person_id = %s", (removed,))
    people = (world.expert, world.viewer, world.assistant, world.co_expert, world.outsider, removed)
    own = {}
    for asking in people:
        async with api_db.request(scope_for(asking)) as conn:
            for person in people:
                found = await opened_page_ids(conn, world.case, person)
                assert found == await served_page_ids(conn, world.case, person)
                assert found == set() or asking == person
                if asking == person:
                    own[person] = found
    first, second, third = world.pages
    assert [own[p] for p in people] == [{first, second}, {first}, {third}, set(), set(), set()]


async def test_a_request_cannot_pass_for_a_job(api_db: Database, world: World) -> None:
    async with api_db.request(scope_for(world.outsider)) as conn:
        await conn.execute("select set_config('app.job_case_id', %s, true)", (str(world.case),))
        for person in (world.expert, world.outsider):
            assert await opened_page_ids(conn, world.case, person) == set()


def test_only_the_apis_role_may_call_it(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select r, has_function_privilege(r, 'app.report_opened_page_ids(uuid, uuid)', 'execute')"
        " from unnest(array['app_api', 'app_worker', 'anon', 'authenticated']) r"
    ).fetchall()
    assert dict(rows) == {"app_api": True, "app_worker": False, "anon": False, "authenticated": False}
