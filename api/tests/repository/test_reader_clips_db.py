"""Clips (`clips`, migration 0235, decision 0040): row-level security, the region check and what never changes.

- A clip belongs to the case: anyone who may see the case's pages (`case.view_content`) sees it; only someone who may
  read pages (`page.read`) adds, renames or removes one, and an added clip carries its own maker.
- The region is four fractions of the page, inside it, at least 2% a side; the page must be one of the case's.
- Page, region, picture, hash and maker never change (trigger); only `label` and `removed_at` do, and the API role
  has no other update grant and no delete grant. The worker cannot read the table.
- Deleting a case leaves no clips (`app.purge_case`, order spliced by 9015).
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

ADD = (
    "insert into app.clips (id, case_id, page_id, region, image_path, sha256, width_px, height_px, created_by)"
    " values (%s, %s, %s, %s, %s, %s, 100, 200, %s)"
)
SHA = "a" * 64


@pytest.fixture
def world(seed: Seed) -> dict[str, Any]:
    expert, assistant, viewer, stranger = seed.person(), seed.person(), seed.person(), seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    elsewhere = seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    return {
        "case": case,
        "elsewhere": elsewhere,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "page": seed.page(case, seed.document(case), 1),
        "foreign_page": seed.page(elsewhere, seed.document(elsewhere), 1),
        "seed": seed,
    }


async def add(
    api_db: Database,
    w: dict[str, Any],
    person: str,
    region: list[float] | None = None,
    *,
    made_by: str | None = None,
    page: str = "page",
    case: str = "case",
) -> uuid.UUID:
    clip_id = uuid.uuid4()
    async with api_db.request(scope_for(w[person])) as conn:
        await conn.execute(
            ADD,
            (
                clip_id,
                w[case],
                w[page],
                region or [0.1, 0.1, 0.6, 0.5],
                f"cases/{w[case]}/clips/{clip_id}.jpg",
                SHA,
                w[made_by or person],
            ),
        )
    return clip_id


async def count(api_db: Database, w: dict[str, Any], person: str) -> int:
    async with api_db.request(scope_for(w[person])) as conn:
        cur = await conn.execute("select count(*) from app.clips where case_id = %s", (w["case"],))
        row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def test_the_case_sees_a_clip_and_nobody_else_does(api_db: Database, world: dict[str, Any]) -> None:
    await add(api_db, world, "assistant")
    for person, seen in (("expert", 1), ("assistant", 1), ("viewer", 1), ("stranger", 0)):
        assert await count(api_db, world, person) == seen, person


async def test_who_may_add_one(api_db: Database, world: dict[str, Any]) -> None:
    await add(api_db, world, "expert")
    await add(api_db, world, "assistant")
    for person, as_person in (("viewer", "viewer"), ("stranger", "stranger"), ("assistant", "expert")):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await add(api_db, world, person, made_by=as_person)


async def test_a_clip_is_of_a_page_of_the_same_case(api_db: Database, world: dict[str, Any]) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        await add(api_db, world, "expert", page="foreign_page")


@pytest.mark.parametrize(
    "region",
    [
        [0.5, 0.1, 0.5, 0.5],
        [0.6, 0.1, 0.4, 0.5],
        [0.1, 0.5, 0.6, 0.2],
        [-0.1, 0.1, 0.6, 0.5],
        [0.1, 0.1, 1.1, 0.5],
        [0.1, 0.1, 0.11, 0.5],
        [0.1, 0.1, 0.6, 0.119],
        [0.1, 0.1, 0.6],
        [0.1, 0.1, 0.6, 0.5, 0.9],
    ],
)
async def test_the_region_is_inside_the_page_and_not_too_small(
    api_db: Database, world: dict[str, Any], region: list[float]
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        await add(api_db, world, "expert", region)


async def test_the_whole_page_and_the_smallest_clip_are_allowed(api_db: Database, world: dict[str, Any]) -> None:
    await add(api_db, world, "expert", [0.0, 0.0, 1.0, 1.0])
    await add(api_db, world, "expert", [0.25, 0.25, 0.5, 0.5])
    await add(api_db, world, "expert", [0.5, 0.5, 0.52, 0.52])


async def test_only_the_label_and_the_removal_change(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    clip_id = await add(api_db, world, "expert")
    async with api_db.request(scope_for(world["assistant"])) as conn:  # anyone who may read pages
        await conn.execute("update app.clips set label = %s, removed_at = now() where id = %s", (b"sealed", clip_id))
    for column, value in (
        ("region", [0.0, 0.0, 1.0, 1.0]),
        ("image_path", "elsewhere.jpg"),
        ("sha256", "b" * 64),
        ("page_id", world["page"]),
        ("created_by", world["assistant"]),
        ("width_px", 5),
    ):
        async with api_db.request(scope_for(world["expert"])) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await conn.execute(f"update app.clips set {column} = %s where id = %s", (value, clip_id))  # noqa: S608
    # Not even the table's owner moves a clip's page, region or picture.
    for column, value in (("region", "{0,0,1,1}"), ("sha256", "b" * 64), ("image_path", "x.jpg")):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(f"update app.clips set {column} = %s where id = %s", (value, clip_id))  # noqa: S608


async def test_a_viewer_and_a_stranger_cannot_rename_or_remove(api_db: Database, world: dict[str, Any]) -> None:
    clip_id = await add(api_db, world, "expert")
    for person in ("viewer", "stranger"):
        async with api_db.request(scope_for(world[person])) as conn:
            cur = await conn.execute("update app.clips set removed_at = now() where id = %s returning 1", (clip_id,))
            assert await cur.fetchone() is None, person
    async with api_db.request(scope_for(world["expert"])) as conn:
        cur = await conn.execute("select removed_at from app.clips where id = %s", (clip_id,))
        assert await cur.fetchone() == (None,)


async def test_nobody_deletes_a_clip_through_the_api_and_the_worker_cannot_read_them(
    api_db: Database, worker_dsn: str, world: dict[str, Any]
) -> None:
    clip_id = await add(api_db, world, "expert")
    async with api_db.request(scope_for(world["expert"])) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute("delete from app.clips where id = %s", (clip_id,))
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("select count(*) from app.clips")


async def test_deleting_a_case_leaves_no_clips(
    api_db: Database, admin: psycopg.Connection, worker_dsn: str, world: dict[str, Any]
) -> None:
    await add(api_db, world, "expert")
    assert "clips" in admin.execute("select app.case_purge_order()").fetchone()[0]  # type: ignore[index]
    admin.execute("update app.cases set status = 'served' where id = %s", (world["case"],))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (world["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        conn.execute("select app.purge_case(%s)", (world["case"],))
    assert admin.execute("select count(*) from app.clips where case_id = %s", (world["case"],)).fetchone() == (0,)
