"""`known_clips` (core/contracts/clips.py, decision 0040): which of the given ids are clips of this case.

Slices E and F check the clips an opinion or a report section places with it. A clip of another case, or an id that
is no clip at all, is not known; a removed clip still is (a figure already placed keeps its picture). It runs on the
caller's connection, so row-level security applies: someone who may not see the case knows no clips.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.contracts.clips import known_clips
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

ADD = (
    "insert into app.clips (id, case_id, page_id, region, image_path, sha256, width_px, height_px, created_by)"
    " values (%s, %s, %s, '{0.1,0.1,0.6,0.5}', %s, %s, 100, 200, %s)"
)


@pytest.fixture
def world(seed: Seed, admin: Any) -> dict[str, Any]:
    expert, stranger = seed.person(), seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    elsewhere = seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")

    pages = iter(range(1, 10))

    def clip(case_id: uuid.UUID, person: uuid.UUID) -> uuid.UUID:
        clip_id = uuid.uuid4()
        page = seed.page(case_id, seed.document(case_id), next(pages))
        admin.execute(ADD, (clip_id, case_id, page, f"cases/{case_id}/clips/{clip_id}.jpg", "a" * 64, person))
        return clip_id

    mine, removed, theirs = clip(case, expert), clip(case, expert), clip(elsewhere, stranger)
    admin.execute("update app.clips set removed_at = now() where id = %s", (removed,))
    return {
        "case": case,
        "elsewhere": elsewhere,
        "expert": expert,
        "stranger": stranger,
        "mine": mine,
        "removed": removed,
        "theirs": theirs,
    }


async def test_a_clip_of_this_case_is_known_and_one_of_another_case_is_not(
    api_db: Database, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await known_clips(conn, world["case"], [world["mine"], world["theirs"], uuid.uuid4()])
    assert found == {world["mine"]}


async def test_a_removed_clip_is_still_known(api_db: Database, world: dict[str, Any]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await known_clips(conn, world["case"], [world["removed"]])
    assert found == {world["removed"]}


async def test_no_ids_is_no_clips_and_repeated_ids_count_once(api_db: Database, world: dict[str, Any]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await known_clips(conn, world["case"], []) == set()
        assert await known_clips(conn, world["case"], iter([world["mine"], world["mine"]])) == {world["mine"]}


async def test_someone_who_cannot_see_the_case_knows_no_clips(api_db: Database, world: dict[str, Any]) -> None:
    async with api_db.request(scope_for(world["stranger"])) as conn:
        assert await known_clips(conn, world["case"], [world["mine"], world["removed"]]) == set()
