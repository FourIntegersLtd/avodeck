"""The `clips` flag (decision 0040) exists from migration 0083 and ships off."""

from __future__ import annotations

import psycopg
import pytest

from app.core import flags
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def test_the_flag_has_one_global_row_that_is_off(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select scope, scope_id, enabled from app.feature_flags where key = 'clips' and scope = 'global'"
    ).fetchall()
    assert rows == [("global", None, False)]


async def test_it_reads_as_off_for_a_person_and_on_when_set_for_them(api_db: Database, seed: Seed) -> None:
    mine, other = seed.person(), seed.person()
    seed.flag("clips", "person", mine)
    async with api_db.request(scope_for(other)) as conn:
        assert (await flags.evaluate(conn))["clips"] is False
    async with api_db.request(scope_for(mine)) as conn:
        assert await flags.is_enabled(conn, "clips") is True
