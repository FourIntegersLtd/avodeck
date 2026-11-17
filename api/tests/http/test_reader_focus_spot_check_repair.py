"""Slice B, focused review (decision 0039): a spot check the expert can always finish.

The draw keeps entry ids. When the pipeline cuts a page's entries again (a split or a replacement) a drawn entry is
gone, and when a page is set aside its entry can no longer be read. Either way the stored draw must end up holding
only entries that exist and can be read, so that the screen and the report's outcome agree and the expert can finish:

- a drawn entry that is gone, or whose page is set aside, and has no answer is replaced by another entry of the
  "not matched" pile not yet drawn (the same seeded method), keeping the answers already given;
- when the pile has none left the draw shrinks (the stored ids are only ones that exist);
- an answer already given is kept with its entry, so the count the report reads stays right;
- a person who cannot answer is never shown a finished check while a replacement is still to be drawn.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SpotCheckOutcome, spot_check_outcome
from app.core.db import Database
from tests.http.test_reader_focus_spot_check_routes import app, read_pages, url, world  # noqa: F401
from tests.support.db import scope_for

pytestmark = pytest.mark.anyio


def stored(admin: psycopg.Connection, w: dict[str, Any]) -> list[str]:
    row = admin.execute("select entry_ids from app.focus_spot_checks where case_id = %s", (w["case"],)).fetchone()
    assert row is not None
    return [str(i) for i in row[0]]


def lose_entry(admin: psycopg.Connection, entry: str) -> None:
    """What cutting a page's entries again does to one entry: it is deleted."""
    admin.execute("delete from app.entry_focus_scores where entry_id = %s", (entry,))
    admin.execute("delete from app.record_entries where id = %s", (entry,))


def all_exist(admin: psycopg.Connection, ids: list[str]) -> bool:
    row = admin.execute(
        "select count(*) from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.id = any(%s::uuid[]) and not p.quarantined",
        (ids,),
    ).fetchone()
    return row == (len(ids),)


async def outcome(api_db: Database, w: dict[str, Any]) -> SpotCheckOutcome:
    async with api_db.request(scope_for(w["expert"])) as conn:
        return await spot_check_outcome(conn, w["case"])


async def finish(client: Any, admin: psycopg.Connection, w: dict[str, Any], view: dict[str, Any]) -> dict[str, Any]:
    """Read and answer every entry the screen lists that has no answer yet; returns the last view."""
    waiting = [e["id"] for e in view["entries"] if e["answer"] is None]
    read_pages(admin, w, w["expert"], [e["id"] for e in view["entries"] if e["answer"] is None and not e["read"]])
    last = view
    for entry in waiting:
        done = await client.put(url(w, f"/answers/{entry}"), json={"answer": "not_relevant"})
        assert done.status_code == 200, done.text
        last = done.json()
    return last


async def test_a_drawn_entry_that_is_gone_is_replaced_and_the_expert_can_finish(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    first = (await client.post(url(world))).json()
    drawn = [e["id"] for e in first["entries"]]
    read_pages(admin, world, world["expert"], drawn[:1])
    assert (await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})).status_code == 200
    gone = drawn[1]
    lose_entry(admin, gone)

    view = (await client.get(url(world))).json()
    ids = [e["id"] for e in view["entries"]]
    assert len(ids) == 5 and gone not in ids
    assert set(drawn) - {gone} <= set(ids)  # the others stay
    (new,) = set(ids) - set(drawn)
    assert new in {str(e) for e in world["entries"]["none"]}  # from the not matched pile, nothing picked twice
    assert [e["answer"] for e in view["entries"] if e["id"] == drawn[0]] == ["relevant"]  # an answer given is kept
    assert sorted(stored(admin, world)) == sorted(ids)  # the draw holds only entries that exist

    last = await finish(client, admin, world, view)
    assert last["answered"] is True
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=5, relevant=1, not_relevant=4)


async def test_the_draw_shrinks_when_the_pile_has_nothing_left_to_draw(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    for entry in world["entries"]["none"]:
        if str(entry) not in drawn:
            lose_entry(admin, str(entry))
    lose_entry(admin, drawn[0])

    view = (await client.get(url(world))).json()
    assert sorted(e["id"] for e in view["entries"]) == sorted(drawn[1:])
    assert sorted(stored(admin, world)) == sorted(drawn[1:])
    last = await finish(client, admin, world, view)
    assert last["answered"] is True
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=4, relevant=0, not_relevant=4)


async def test_an_answered_entry_that_is_gone_keeps_its_answer_and_is_not_replaced(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn[:1])
    assert (await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})).status_code == 200
    lose_entry(admin, drawn[0])

    view = (await client.get(url(world))).json()
    assert sorted(e["id"] for e in view["entries"]) == sorted(drawn[1:])
    assert sorted(stored(admin, world)) == sorted(drawn)  # the answer stays counted with its entry
    last = await finish(client, admin, world, view)
    assert last["answered"] is True
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=5, relevant=1, not_relevant=4)


async def test_a_drawn_entry_whose_page_is_set_aside_is_replaced_like_one_that_is_gone(
    client_for: Any,
    admin: psycopg.Connection,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    aside = drawn[2]
    admin.execute("update app.pages set quarantined = true where id = %s", (world["page_of"][uuid.UUID(aside)],))
    stuck = await client.post(f"/v1/cases/{world['case']}/entries/{aside}/read", json={"dwell_seconds": 5})
    assert stuck.status_code == 404  # it cannot be read, so it could never be answered

    view = (await client.get(url(world))).json()
    ids = [e["id"] for e in view["entries"]]
    assert len(ids) == 5 and aside not in ids
    assert all_exist(admin, stored(admin, world)) and sorted(stored(admin, world)) == sorted(ids)
    last = await finish(client, admin, world, view)
    assert last["answered"] is True
    assert await outcome(api_db, world) == SpotCheckOutcome(done=True, drawn=5, relevant=0, not_relevant=5)


async def test_someone_who_cannot_answer_is_not_shown_a_finished_check_while_a_replacement_is_due(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    expert = await client_for(world["expert"])
    drawn = [e["id"] for e in (await expert.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn)
    for entry in drawn[1:]:
        assert (await expert.put(url(world, f"/answers/{entry}"), json={"answer": "not_relevant"})).status_code == 200
    lose_entry(admin, drawn[0])  # the only one still to answer is gone
    seen = (await (await client_for(world["viewer"])).get(url(world))).json()
    assert seen["answered"] is False
