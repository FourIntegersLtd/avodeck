"""Slice A: `GET /v1/cases/{id}/process` says since when the records are being sorted for the focused review (FR-18).

`sort` is null when no sort is under way. Else `queued_at` is when it was asked for and `started_at` when it began, null
while it waits behind other work, also when it had begun and was put back to wait. Times only, never an estimate. The AI
read is part of the sort that queued it, so the times stay that sort's while it runs. A running sort is told before one
that waits behind it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from tests.support.auth import cookie_header
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
TEN = dt.datetime(2026, 1, 5, 10, 0, tzinfo=dt.UTC)


def at(minutes: int) -> dt.datetime:
    return TEN + dt.timedelta(minutes=minutes)


def job(
    admin: psycopg.Connection, seed: Seed, case: uuid.UUID, kind: str, asked: int, begun: int | None, *more: str
) -> None:
    """A job asked for and begun at those minutes past ten, `running` once begun, then in each status of `more`."""
    made = seed.job(case, kind=kind)
    admin.execute("update app.jobs set created_at = %s where id = %s", (at(asked), made))
    if begun is not None:
        admin.execute("update app.jobs set status = 'running', started_at = %s where id = %s", (at(begun), made))
    for status in more:
        admin.execute("update app.jobs set status = %s where id = %s", (status, made))


@pytest.fixture
def world(seed: Seed) -> tuple[uuid.UUID, uuid.UUID]:
    expert = seed.person()
    return expert, seed.case(seed.org(members={expert: "owner"}), expert)


async def sort_of(app: Any, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]) -> dict[str, dt.datetime | None] | None:
    expert, case = world
    headers = {"cookie": cookie_header(seed.session(expert))}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
        got = await client.get(f"/v1/cases/{case}/process", headers=headers)
    assert got.status_code == 200, got.status_code
    sort = got.json()["sort"]
    return None if sort is None else {k: v and dt.datetime.fromisoformat(v) for k, v in sort.items()}


async def test_no_sort_under_way_has_no_times(
    app: Any, admin: psycopg.Connection, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]
) -> None:
    assert await sort_of(app, seed, world) is None
    job(admin, seed, world[1], "score_focus", 0, 1, "done")
    job(admin, seed, world[1], "process_pages", 2, 3)
    assert await sort_of(app, seed, world) is None


async def test_a_waiting_sort_has_no_start_and_a_running_one_has(
    app: Any, admin: psycopg.Connection, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]
) -> None:
    job(admin, seed, world[1], "score_focus", 5, None)
    assert await sort_of(app, seed, world) == {"queued_at": at(5), "started_at": None}
    job(admin, seed, world[1], "score_focus", 0, 1)
    assert await sort_of(app, seed, world) == {"queued_at": at(0), "started_at": at(1)}, "the running one is told"


async def test_the_times_stay_the_sort_s_while_its_ai_read_runs(
    app: Any, admin: psycopg.Connection, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]
) -> None:
    job(admin, seed, world[1], "score_focus", 0, 1, "done")
    job(admin, seed, world[1], "score_focus", 10, 11, "done")
    job(admin, seed, world[1], "read_focus_entries", 14, 15)
    assert await sort_of(app, seed, world) == {"queued_at": at(10), "started_at": at(11)}


async def test_a_sort_paused_to_go_on_later_is_still_under_way(
    app: Any, admin: psycopg.Connection, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]
) -> None:
    job(admin, seed, world[1], "score_focus", 0, 1, "paused")
    assert await sort_of(app, seed, world) == {"queued_at": at(0), "started_at": at(1)}


async def test_a_sort_that_had_begun_and_waits_to_be_tried_again_has_no_start(
    app: Any, admin: psycopg.Connection, seed: Seed, world: tuple[uuid.UUID, uuid.UUID]
) -> None:
    job(admin, seed, world[1], "score_focus", 0, 1, "failed", "queued")
    assert await sort_of(app, seed, world) == {"queued_at": at(0), "started_at": None}
