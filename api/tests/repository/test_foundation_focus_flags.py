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
