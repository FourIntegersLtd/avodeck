"""`focus_index_date` (core/contracts/focus.py): the date of the event the case is about, as the expert gave it when
they confirmed a focus version (decision 0039, always-shown window). Setup writes it into the version snapshot as the
top-level key `index_date` (`YYYY-MM-DD`); the scorer reads it here. A missing key, null or a value that is not a date
gives None, never an error: older versions have no key.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import focus_index_date
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def snapshot(**extra: Any) -> dict[str, Any]:
    return {"issues": [{"id": str(uuid.uuid4()), "number": 1, "text": "An issue"}], "terms": [], **extra}


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert = seed.person()
    return {"expert": expert, "case": seed.case(seed.org(kind="team", members={expert: "owner"}), expert)}


async def test_a_snapshot_with_a_date_returns_it(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date="2021-03-04"))
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"]) == date(2021, 3, 4)


async def test_the_current_version_is_used_unless_one_is_named(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date="2021-03-04"))
    add_focus_version(admin, world["case"], 2, world["expert"], snapshot(index_date="2022-05-06"))
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"]) == date(2022, 5, 6)
        assert await focus_index_date(conn, world["case"], 1) == date(2021, 3, 4)
        assert await focus_index_date(conn, world["case"], 9) is None


async def test_a_snapshot_without_the_key_or_with_null_returns_none(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot())
    add_focus_version(admin, world["case"], 2, world["expert"], snapshot(index_date=None))
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"], 1) is None
        assert await focus_index_date(conn, world["case"], 2) is None


@pytest.mark.parametrize("bad", ["not a date", "2021-13-40", "04/03/2021", "", 20210304, ["2021-03-04"], True])
async def test_a_malformed_value_returns_none(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], bad: object
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date=bad))
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"]) is None


async def test_someone_who_cannot_see_the_case_gets_none(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], seed: Seed
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date="2021-03-04"))
    async with api_db.request(scope_for(seed.person())) as conn:
        assert await focus_index_date(conn, world["case"]) is None
