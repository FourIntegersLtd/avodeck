"""The three flags that carry the focused-review work (decision 0039) exist from migration 0080 and ship off."""

from __future__ import annotations

import psycopg
import pytest

from app.core import flags
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

FOCUS_FLAGS = ("verify_at_cite", "focus_filter", "focus_ai_terms")


def test_each_flag_has_a_global_row_that_is_off(admin: psycopg.Connection) -> None:
    for key in FOCUS_FLAGS:
        rows = admin.execute(
            "select scope, scope_id, enabled from app.feature_flags where key = %s and scope = 'global'", (key,)
        ).fetchall()
        assert rows == [("global", None, False)], key


async def test_they_read_as_off_for_a_person(api_db: Database, seed: Seed) -> None:
    person = seed.person()
    async with api_db.request(scope_for(person)) as conn:
        found = await flags.evaluate(conn)
        for key in FOCUS_FLAGS:
            assert found[key] is False
            assert await flags.is_enabled(conn, key) is False


async def test_a_flag_set_on_for_one_person_is_on_only_for_them(api_db: Database, seed: Seed) -> None:
    mine, other = seed.person(), seed.person()
    seed.flag("focus_filter", "person", mine)
    async with api_db.request(scope_for(mine)) as conn:
        assert await flags.is_enabled(conn, "focus_filter") is True
    async with api_db.request(scope_for(other)) as conn:
        assert await flags.is_enabled(conn, "focus_filter") is False


async def test_a_job_sees_the_flags_set_for_its_cases_named_expert(worker_dsn: str, seed: Seed) -> None:
    """The routes read a flag for the signed-in person; the worker has no person, so it reads it for the case's named
    expert (their own flags and those of the organisations they belong to). Another person's or organisation's flag
    is never seen, and neither is the expert's flag in a case that is not the job's."""
    expert, other = seed.person(), seed.person()
    mine, theirs = seed.org(members={expert: "expert"}), seed.org(members={other: "expert"})
    case = seed.case(mine, expert)
    seed.flag("focus_filter", "person", expert)
    seed.flag("focus_ai_terms", "organisation", mine)
    seed.flag("verify_at_cite", "person", other)
    seed.flag("verify_at_cite", "organisation", theirs)
    worker = Database(worker_dsn, max_size=1)
    await worker.open()
    try:
        async with worker.job(case) as conn:
            found = await flags.evaluate(conn)
    finally:
        await worker.close()
    assert (found["focus_filter"], found["focus_ai_terms"], found["verify_at_cite"]) == (True, True, False)


async def test_a_job_does_not_see_flags_of_an_organisation_the_expert_has_left(worker_dsn: str, seed: Seed) -> None:
    expert = seed.person()
    org = seed.org(members={expert: "expert"})
    case = seed.case(org, expert)
    seed.flag("focus_filter", "organisation", org)
    seed.end_membership(org, expert)
    worker = Database(worker_dsn, max_size=1)
    await worker.open()
    try:
        async with worker.job(case) as conn:
            assert await flags.is_enabled(conn, "focus_filter") is False
    finally:
        await worker.close()
