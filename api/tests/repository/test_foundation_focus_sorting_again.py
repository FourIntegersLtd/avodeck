"""`sorting_again`: a further sort of the same confirmed version leaves the last finished order readable.

Setting one page aside queues a sort. `scoring_status` stays `scoring` for the final check and the spot check, which
must wait; the reader goes on showing the order the last finished sort left, and says that it is being updated.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.repository.test_foundation_focus_route_status import frozen, ran
from tests.repository.test_foundation_focus_status import score, sort_job, status, world  # noqa: F401  (fixture)
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

UNDER_WAY = pytest.mark.parametrize(
    "path", [(), ("running",), ("running", "paused")], ids=["queued", "running", "paused"]
)


async def again(api_db: Database, world: dict[str, Any], who: str = "expert") -> bool:  # noqa: F811
    async with api_db.request(scope_for(world[who])) as conn:
        return await focus.sorting_again(conn, world["case"])


def job(admin: psycopg.Connection, seed: Seed, world: dict[str, Any], kind: str, made: int, *path: str) -> uuid.UUID:  # noqa: F811
    """A job queued `made` minutes after the version was confirmed (an hour ago). It starts a minute later and ends
    two minutes after that, as the worker records it."""
    found = seed.job(world["case"], kind=kind)
    at = "now() - interval '60 minutes' + make_interval(mins => %s)"
    admin.execute(f"update app.jobs set created_at = {at} where id = %s", (made, found))
    for state in path:
        admin.execute("update app.jobs set status = %s where id = %s", (state, found))
    if path:
        admin.execute(f"update app.jobs set started_at = {at} where id = %s", (made + 1, found))
    if path and path[-1] in ("done", "failed"):
        admin.execute(f"update app.jobs set finished_at = {at} where id = %s", (made + 3, found))
    return found


def confirmed(admin: psycopg.Connection, world: dict[str, Any], number: int, *routes: str, ago: int = 60) -> uuid.UUID:  # noqa: F811
    version = add_focus_version(admin, world["case"], number, world["expert"], frozen(*routes))
    with admin.transaction():
        admin.execute("alter table app.focus_versions disable trigger user")
        admin.execute(
            "update app.focus_versions set created_at = now() - make_interval(mins => %s) where id = %s", (ago, version)
        )
        admin.execute("alter table app.focus_versions enable trigger user")
    return version


@UNDER_WAY
async def test_the_last_finished_order_stands_while_the_same_version_is_sorted_again(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    path: tuple[str, ...],
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    sort_job(admin, seed, world, "running", "done", age=10)
    assert not await again(api_db, world), "nothing is under way"
    sort_job(admin, seed, world, *path)
    assert await again(api_db, world)
    assert await status(api_db, world) == "scoring", "those that must wait still wait"
    assert not await again(api_db, world, "outsider")


@UNDER_WAY
async def test_a_first_sort_leaves_no_order_to_show(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    path: tuple[str, ...],
) -> None:
    assert not await again(api_db, world), "no focus was confirmed"
    add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    sort_job(admin, seed, world, *path)
    assert not await again(api_db, world)


async def test_the_order_of_an_earlier_version_does_not_stand_for_a_new_one(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    sort_job(admin, seed, world, "running", "done", age=10)
    add_focus_version(admin, world["case"], 2, world["expert"], frozen("words"))
    sort_job(admin, seed, world, "running")
    assert not await again(api_db, world)


async def test_an_order_with_a_search_that_left_no_record_is_not_a_finished_one(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", "meaning"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    sort_job(admin, seed, world)
    assert not await again(api_db, world)
    ran(admin, world, version, "meaning", "failed")
    assert await again(api_db, world), "a search that failed is stated; the sort finished"


async def test_a_version_from_before_searches_were_recorded_keeps_its_order_too(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world)
    assert await again(api_db, world)


async def test_a_sort_that_failed_is_not_one_under_way(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world, "running", "failed")
    assert not await again(api_db, world)


async def test_the_first_ai_read_is_part_of_the_first_sort(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """The sort stores its order and queues the read together. Until that first read has ended no order was finished,
    even when a page is set aside meanwhile and sorted again."""
    version = confirmed(admin, world, 1, "words", "ai_read")
    score(admin, world, version)
    for route in ("words", "ai_read"):
        ran(admin, world, version, route)
    job(admin, seed, world, focus.SCORE_FOCUS, 1, "running", "done")  # ends at 4
    read = job(admin, seed, world, focus.READ_FOCUS, 3, "running")
    assert not await again(api_db, world)
    job(admin, seed, world, focus.SCORE_FOCUS, 6, "running", "done")
    job(admin, seed, world, focus.SCORE_FOCUS, 12)
    assert not await again(api_db, world)
    admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (read,))
    assert await again(api_db, world), "the first read has ended: the sort still waiting is a further one"


@pytest.mark.parametrize("ended", ["done", "failed"])
async def test_a_further_ai_read_leaves_the_order_as_it_was(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    ended: str,
) -> None:
    version = confirmed(admin, world, 1, "words", "ai_read")
    score(admin, world, version)
    for route in ("words", "ai_read"):
        ran(admin, world, version, route)
    job(admin, seed, world, focus.SCORE_FOCUS, 1, "running", "done")
    job(admin, seed, world, focus.READ_FOCUS, 3, "running", ended)
    job(admin, seed, world, focus.SCORE_FOCUS, 10, "running", "done")
    job(admin, seed, world, focus.READ_FOCUS, 12)
    assert await status(api_db, world) == "scoring"
    assert await again(api_db, world)


async def test_an_ai_read_after_a_first_sort_with_nothing_to_ask_leaves_the_order(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = confirmed(admin, world, 1, "words", "ai_read")
    score(admin, world, version)
    for route in ("words", "ai_read"):
        ran(admin, world, version, route)
    job(admin, seed, world, focus.SCORE_FOCUS, 1, "running", "done")
    job(admin, seed, world, focus.SCORE_FOCUS, 10, "running", "done")
    job(admin, seed, world, focus.READ_FOCUS, 12, "running")
    assert await again(api_db, world)


async def test_a_sort_started_under_an_earlier_version_finished_no_order_of_this_one(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = confirmed(admin, world, 1, "words", "ai_read", ago=57)  # confirmed at 3
    score(admin, world, version)
    for route in ("words", "ai_read"):
        ran(admin, world, version, route)
    job(admin, seed, world, focus.SCORE_FOCUS, 1, "running", "done")  # started at 2, ended at 4
    job(admin, seed, world, focus.SCORE_FOCUS, 5, "running", "done")
    job(admin, seed, world, focus.READ_FOCUS, 7, "running")
    assert not await again(api_db, world)


async def test_a_version_confirmed_while_we_look_has_no_order_yet(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sort under way is then the new version's first, though the version read a moment before has its order."""
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    score(admin, world, version)
    ran(admin, world, version, "words")
    really = focus.scoring_status

    async def confirmed_meanwhile(conn: psycopg.AsyncConnection, case_id: uuid.UUID) -> focus.ScoringStatus:
        add_focus_version(admin, case_id, 2, world["expert"], frozen("words"))
        sort_job(admin, seed, world)
        return await really(conn, case_id)

    monkeypatch.setattr(focus, "scoring_status", confirmed_meanwhile)
    assert not await again(api_db, world)
