"""Reading an entry from the groups (migration 0233; decision 0039).

- `page_reads.via` may be `entry`; the read is chained and hashed like every other read.
- `page_pictures_served`: one row for each person and page (the first time that person was sent the picture at full
  size). Each person sees and adds only their own row, and only on a case they may view; nobody changes or deletes one.
  It holds ids and a time only. Deleting the case (`app.purge_case`) leaves none: they go with their pages.
- `repo.record_read_once` adds a read only when the person has none for the page, also when two calls race.
"""

from __future__ import annotations

import asyncio
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.reader import repo
from tests.support.db import scope_for
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, Any]:
    expert, assistant, viewer, stranger = seed.person(), seed.person(), seed.person(), seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    page = seed.page(case, seed.document(case), 1)
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "page_id": page,
        "version": version_page(admin, case, page),
    }


async def serve(conn: psycopg.AsyncConnection, w: dict[str, Any]) -> None:
    await repo.record_served(conn, w["case"], w["page_id"], w["expert"], w["version"])


async def test_an_entry_read_is_chained_like_any_other(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await repo.record_read(conn, world["case"], world["page_id"], world["expert"], 30, via="entry")
    row = admin.execute(
        "select via, counts_for_citing, hash is not null from app.page_reads where page_id = %s", (world["page_id"],)
    ).fetchone()
    assert row == ("entry", True, True)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via) values (%s, %s, %s, 1, 'x')",
            (world["case"], world["page_id"], world["expert"]),
        )


async def test_the_picture_served_is_kept_once_for_each_person_and_page(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    for _ in range(2):
        async with api_db.request(scope_for(world["expert"])) as conn:
            await serve(conn, world)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await repo.was_served(conn, world["page_id"], world["expert"], world["version"]) is True
    async with api_db.request(scope_for(world["assistant"])) as conn:
        assert await repo.was_served(conn, world["page_id"], world["assistant"], world["version"]) is False
    count = admin.execute(
        "select count(*) from app.page_pictures_served where page_id = %s", (world["page_id"],)
    ).fetchone()
    assert count == (1,)


async def test_each_person_sees_only_their_own_row_and_adds_only_their_own(
    api_db: Database, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await serve(conn, world)
    async with api_db.request(scope_for(world["assistant"])) as conn:
        cur = await conn.execute("select count(*) from app.page_pictures_served")
        assert await cur.fetchone() == (0,)
    sql = (
        "insert into app.page_pictures_served (page_id, person_id, case_id, source_version_id)"
        f" values (%s, %s, '{world['case']}', '{world['version']}')"
    )
    async with api_db.request(scope_for(world["assistant"])) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute(sql, (world["page_id"], world["expert"]))  # as somebody else
    async with api_db.request(scope_for(world["stranger"])) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute(sql, (world["page_id"], world["stranger"]))  # on a case they cannot see


async def test_nobody_changes_or_deletes_a_served_row(api_db: Database, world: dict[str, Any]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await serve(conn, world)
    for sql in ("update app.page_pictures_served set created_at = now()", "delete from app.page_pictures_served"):
        async with api_db.request(scope_for(world["expert"])) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await conn.execute(sql)


async def test_a_read_is_added_once_also_when_two_calls_race(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async def read(seconds: int) -> bool:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await repo.record_read_once(
                conn, world["case"], world["page_id"], world["expert"], seconds, via="entry"
            )

    results = await asyncio.gather(read(5), read(6))
    assert sorted(results) == [False, True]
    count = admin.execute("select count(*) from app.page_reads where page_id = %s", (world["page_id"],)).fetchone()
    assert count == (1,)
    assert await read(7) is False


async def test_deleting_the_case_leaves_no_served_rows(
    api_db: Database, admin: psycopg.Connection, worker_dsn: str, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await serve(conn, world)
    admin.execute("update app.cases set status = 'served' where id = %s", (world["case"],))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (world["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        conn.execute("select app.purge_case(%s)", (world["case"],))
    row = admin.execute(
        "select count(*) from app.page_pictures_served where page_id = %s", (world["page_id"],)
    ).fetchone()
    assert row == (0,)
