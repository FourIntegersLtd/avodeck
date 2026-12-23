"""A point rests on a checked fact, also after a check is undone, and only an accepted point goes stale."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
import pytest

from tests.fixtures.write.world import PLAN, World
from tests.http.test_write_opinion_routes import opinion
from tests.http.test_write_point_from_fact import app, body, cell, combo, count_points, links, reads, world
from tests.support.db import ClientFor

__all__ = ["app", "cell", "combo", "reads", "world"]  # fixtures shared with points from a fact

pytestmark = pytest.mark.anyio


def set_fact(admin: psycopg.Connection, fact: uuid.UUID, status: str) -> None:
    admin.execute("update app.facts set status = %s where id = %s", (status, fact))


def point(admin: psycopg.Connection, w: World) -> tuple[uuid.UUID, str, str, int]:
    row = admin.execute("select id, status, side, version from app.points where case_id = %s", (w.case,)).fetchone()
    assert row is not None
    return row[0], row[1], row[2], row[3]


def suggest(admin: psycopg.Connection, w: World) -> None:
    admin.execute(
        "insert into app.points (case_id, question_id, fact_id, side, status, origin, reason)"
        " values (%s, %s, %s, 'neutral', 'suggested', 'ai', 'dated result')",
        (w.case, w.question, w.verified),
    )


def dismiss(admin: psycopg.Connection, w: World) -> None:
    suggest(admin, w)
    admin.execute(
        "update app.points set status = 'dismissed', dismissed_reason = 'not relevant' where case_id = %s", (w.case,)
    )


def undone_then_checked(admin: psycopg.Connection, w: World) -> None:
    suggest(admin, w)
    admin.execute("update app.points set status = 'accepted' where case_id = %s", (w.case,))
    set_fact(admin, w.verified, "suggested")
    set_fact(admin, w.verified, "verified")


@pytest.mark.parametrize("before", ["accepted", "suggested"])
async def test_a_point_on_a_fact_no_longer_checked_cannot_be_accepted(
    client_for: ClientFor, world: World, admin: psycopg.Connection, before: str
) -> None:
    suggest(admin, world)
    if before == "accepted":
        admin.execute("update app.points set status = 'accepted' where case_id = %s", (world.case,))
    set_fact(admin, world.verified, "suggested")
    found, status, _, version = point(admin, world)
    client = await client_for(world.expert)
    got = await client.patch(
        world.url(f"points/{found}"), json={"status": "accepted"}, headers={"If-Match": f'"{version}"'}
    )
    assert got.status_code == 409, got.text
    assert got.json()["error"]["code"] == "not_checked"
    assert point(admin, world)[1] == status


@pytest.mark.parametrize("before", [suggest, dismiss, undone_then_checked])
async def test_from_fact_takes_up_a_point_that_is_not_accepted(
    client_for: ClientFor, world: World, admin: psycopg.Connection, before: Callable[..., None]
) -> None:
    before(admin, world)
    existing = point(admin, world)[0]
    client = await client_for(world.expert)
    got = await client.post(world.url("points/from-fact"), json=body(world, side="supports_claim"))
    assert got.status_code == 201, got.text
    out = got.json()
    assert (out["id"], out["status"], out["side"]) == (str(existing), "accepted", "supports_claim")
    assert got.headers["etag"] == f'"{out["version"]}"'
    assert links(admin, world) == [(str(world.verified), str(world.question), "confirmed")]
    assert count_points(admin, world) == 1


@pytest.mark.parametrize("before", [suggest, dismiss])
async def test_only_an_accepted_point_goes_stale(
    admin: psycopg.Connection, world: World, before: Callable[..., None]
) -> None:
    before(admin, world)
    status = point(admin, world)[1]
    for change in ("suggested", "verified", "rejected"):
        set_fact(admin, world.verified, change)
        assert point(admin, world)[1] == status


async def while_being_undone(
    admin: psycopg.Connection, fact: uuid.UUID, send: Callable[[], Awaitable[Any]]
) -> Any:
    """Send the request while an undo of the fact's check is made but not yet committed."""
    with admin.transaction():
        set_fact(admin, fact, "suggested")
        task = asyncio.ensure_future(send())
        await asyncio.wait({task}, timeout=2.0)
    return await task


async def test_from_fact_waits_for_an_undo_in_progress(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world.expert)
    got = await while_being_undone(
        admin, world.verified, lambda: client.post(world.url("points/from-fact"), json=body(world))
    )
    assert got.status_code == 422, got.text
    assert (count_points(admin, world), links(admin, world)) == (0, [])


async def test_adding_a_point_waits_for_an_undo_in_progress(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world.expert)
    made = await client.post(world.url("points/from-fact"), json=body(world))
    assert made.status_code == 201, made.text
    admin.execute("delete from app.points where case_id = %s", (world.case,))
    url = world.url(f"questions/{world.question}/points")
    add = {"fact_id": str(world.verified), "side": "neutral"}
    got = await while_being_undone(admin, world.verified, lambda: client.post(url, json=add))
    assert got.status_code == 422, got.text
    assert count_points(admin, world) == 0


async def test_saving_an_opinion_waits_for_an_undo_in_progress(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world.expert)
    url = world.url(f"questions/{world.question}/opinion")
    assert PLAN in opinion(world)["citation_refs"][0]["quote_verbatim"]
    got = await while_being_undone(
        admin, world.verified, lambda: client.put(url, json=opinion(world), headers={"If-Match": '"0"'})
    )
    assert got.status_code == 422, got.text
    assert admin.execute("select count(*) from app.opinions where case_id = %s", (world.case,)).fetchone() == (0,)
