"""`app.focus_newest_version` (migration 0079) is the version guard's own helper (locked down in migration 0083).

It is SECURITY DEFINER and answers for any case, so the API role must not be able to call it: it would tell
someone whether another case has a focus (rule 9). The guard that uses it runs as its owner, so confirming a focus
still numbers the versions one after the last.
"""

from __future__ import annotations

import json

import psycopg
import pytest
from psycopg import errors
from psycopg.types.json import Jsonb

from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

FUNCTION = "app.focus_newest_version(uuid)"


@pytest.mark.parametrize("role", ["app_api", "app_worker", "public"])
def test_no_runtime_role_can_run_it(admin: psycopg.Connection, role: str) -> None:
    row = admin.execute("select has_function_privilege(%s, %s::regprocedure, 'execute')", (role, FUNCTION)).fetchone()
    assert row == (False,), role


async def test_the_api_cannot_ask_another_cases_version_count(api_db: Database, seed: Seed) -> None:
    mine, theirs = seed.person(), seed.person()
    other_case = seed.case(seed.org(kind="team", members={theirs: "owner"}), theirs)
    async with api_db.request(scope_for(mine)) as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            await conn.execute("select app.focus_newest_version(%s)", (other_case,))


async def test_the_expert_can_still_confirm_versions_one_after_the_last(api_db: Database, seed: Seed) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    snapshot = Jsonb(json.loads('{"issues": [], "terms": []}'))
    insert = "insert into app.focus_versions (case_id, version, snapshot, confirmed_by) values (%s, %s, %s, %s)"
    async with api_db.request(scope_for(expert)) as conn:
        await conn.execute(insert, (case, 1, snapshot, expert))
        await conn.execute(insert, (case, 2, snapshot, expert))
    async with api_db.request(scope_for(expert)) as conn:
        with pytest.raises(errors.Error) as refused:
            await conn.execute(insert, (case, 4, snapshot, expert))
    assert "numbered one after the last" in str(refused.value)
