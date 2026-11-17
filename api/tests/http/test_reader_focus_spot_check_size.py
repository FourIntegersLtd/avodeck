"""Slice B, focused review (decision 0039): a spot check smaller than intended is visible, and honest.

The draw is meant to be 5 entries of the "not matched" pile (all of them when fewer). Setting pages aside can leave
fewer live entries to draw from:

- the view says the intended size and the number drawn, so the screen and the report can tell a short check;
- the draw shrinks only when no other live entry of the pile is left to draw, and grows back to the intended size
  when entries become available again (a page restored), keeping every answer already given.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SpotCheckOutcome
from app.core.db import Database
from tests.http.test_reader_focus_spot_check_repair import finish, outcome, stored
from tests.http.test_reader_focus_spot_check_routes import app, read_pages, url, world  # noqa: F401
from tests.support.db import scope_for

pytestmark = pytest.mark.anyio


def set_aside(admin: psycopg.Connection, w: dict[str, Any], entries: list[Any], aside: bool = True) -> None:
    for entry in entries:
        admin.execute(
            "update app.pages set quarantined = %s where id = %s", (aside, w["page_of"][uuid.UUID(str(entry))])
        )


async def test_the_view_says_the_intended_size_and_the_number_drawn(
    client_for: Any,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    view = (await client.post(url(world))).json()
    assert (view["intended_size"], view["drawn_size"]) == (5, 5)
    assert (await client.get(url(world))).json()["drawn_size"] == 5


async def test_the_draw_does_not_shrink_while_another_live_entry_can_be_drawn(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    set_aside(admin, world, drawn[:3])  # three of the five; the pile has three live entries not drawn
    view = (await client.get(url(world))).json()
    assert (view["intended_size"], view["drawn_size"], len(view["entries"])) == (5, 5, 5)


async def test_a_shrunk_draw_says_so_and_grows_back_when_the_pages_are_restored(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn[:1])
    assert (await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})).status_code == 200
    spare = [e for e in world["entries"]["none"] if str(e) not in drawn]
    set_aside(admin, world, spare + drawn[1:3])  # nothing else live to draw from: five becomes three

    short = (await client.get(url(world))).json()
    assert (short["intended_size"], short["drawn_size"], len(short["entries"])) == (5, 3, 3)
    assert sorted(stored(admin, world)) == sorted([drawn[0], *drawn[3:]])
    last = await finish(client, admin, world, short)
    assert last["answered"] is True
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=3, relevant=1, not_relevant=2)

    set_aside(admin, world, spare + drawn[1:3], aside=False)  # the pages are back before anything else changes
    grown = (await client.get(url(world))).json()
    assert (grown["intended_size"], grown["drawn_size"], len(grown["entries"])) == (5, 5, 5)
    assert [e["answer"] for e in grown["entries"] if e["id"] == drawn[0]] == ["relevant"]  # answers are kept
    assert set(drawn[:1] + drawn[3:]) <= {e["id"] for e in grown["entries"]}
    assert grown["answered"] is False  # the new entries are still to be answered
    assert await outcome(api_db, world) == SpotCheckOutcome(done=False, drawn=5, relevant=1, not_relevant=2)


async def test_an_empty_draw_from_set_aside_pages_says_it_was_meant_to_be_larger(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world))
    set_aside(admin, world, world["entries"]["none"])
    view = (await client.get(url(world))).json()
    assert (view["intended_size"], view["drawn_size"], view["entries"]) == (5, 0, [])
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=0, relevant=0, not_relevant=0)


async def test_a_pile_that_is_really_small_is_not_called_short(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    for entry in world["entries"]["none"][3:]:  # three entries left in the pile (deleted, not set aside)
        admin.execute("delete from app.entry_focus_scores where entry_id = %s", (entry,))
        admin.execute("delete from app.record_entries where id = %s", (entry,))
    client = await client_for(world["expert"])
    view = (await client.post(url(world))).json()
    assert (view["intended_size"], view["drawn_size"]) == (3, 3)
