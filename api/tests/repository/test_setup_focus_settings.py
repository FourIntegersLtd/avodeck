"""The one optional date of a case's focus (slice C, migration 0391; decision 0039).

One row per case holds the date of the event the case is about while it waits for the next confirm. The named
expert writes; anyone who can see the case's content reads; nobody else sees a row (rule 9, row-level security
repeats the check). The table goes with the case.
"""

from __future__ import annotations

import uuid
from datetime import date

import psycopg
import pytest

from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

INSERT = "insert into app.focus_settings (case_id, index_date) values (%(c)s, '2025-01-02')"


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert, assistant, viewer, outsider = (seed.person() for _ in range(4))
    org = seed.org(kind="team", members={expert: "expert", assistant: "assistant", viewer: "expert"})
    seed.org(kind="personal", members={outsider: "owner"})
    case = seed.case(org, expert, status="active", members={assistant: "assistant", viewer: "viewer"})
    return {"expert": expert, "assistant": assistant, "viewer": viewer, "outsider": outsider, "case": case}


def test_one_nullable_index_date_and_period_per_case(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select column_name, data_type, is_nullable from information_schema.columns"
        " where table_schema = 'app' and table_name = 'focus_settings' order by column_name"
    ).fetchall()
    assert rows == [
        ("case_id", "uuid", "NO"),
        ("created_at", "timestamp with time zone", "NO"),
        ("index_date", "date", "YES"),
        ("period_end", "date", "YES"),
        ("period_start", "date", "YES"),
        ("updated_at", "timestamp with time zone", "NO"),
    ]


async def test_the_named_expert_writes_and_reads(api_db: Database, world: dict[str, uuid.UUID]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await conn.execute(INSERT, {"c": world["case"]})
        await conn.execute("update app.focus_settings set index_date = null where case_id = %s", (world["case"],))
        await conn.execute(
            "update app.focus_settings set index_date = '2025-03-04' where case_id = %s", (world["case"],)
        )
        row = await (await conn.execute("select index_date from app.focus_settings")).fetchone()
    assert row == (date(2025, 3, 4),)


@pytest.mark.parametrize("who", ["assistant", "viewer"])
async def test_a_member_reads_but_does_not_write(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], who: str
) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with api_db.request(scope_for(world[who])) as conn:
            await conn.execute(INSERT, {"c": world["case"]})
    admin.execute(INSERT, {"c": world["case"]})
    async with api_db.request(scope_for(world[who])) as conn:
        row = await (await conn.execute("select count(*) from app.focus_settings")).fetchone()
        changed = await conn.execute("update app.focus_settings set index_date = null")
    assert row == (1,) and changed.rowcount == 0


async def test_an_outsider_sees_nothing_and_changes_nothing(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    admin.execute(INSERT, {"c": world["case"]})
    async with api_db.request(scope_for(world["outsider"])) as conn:
        row = await (await conn.execute("select count(*) from app.focus_settings")).fetchone()
        changed = await conn.execute("update app.focus_settings set index_date = null")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute(INSERT, {"c": world["case"]})
    assert row == (0,) and changed.rowcount == 0


async def test_the_row_cannot_be_deleted_by_the_app_but_goes_with_the_case(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    admin.execute(INSERT, {"c": world["case"]})
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with api_db.request(scope_for(world["expert"])) as conn:
            await conn.execute("delete from app.focus_settings")
    assert "focus_settings" in (admin.execute("select app.case_purge_order()").fetchone() or ([],))[0]
