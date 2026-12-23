"""`POST .../points/from-fact` (U-049): a checked fact goes to Points against in one step.

It confirms the fact's link to the question and places the point on a side, in one transaction. Only the
named expert, only a checked fact, once per question.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.db import Database
from app.features.write.ports import ConfirmedLinks
from app.features.write.services import WriteServices, configure
from tests.fixtures.write.world import Reads, World, app_for, build
from tests.support.contracts import add_question
from tests.support.db import ClientFor
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture(autouse=True)
def cell() -> Iterator[None]:
    configure(WriteServices(links=ConfirmedLinks()))
    yield
    configure(None)


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    return build(seed, admin, combo, reads)


def body(w: World, **over: Any) -> dict[str, str]:
    return {"fact_id": str(w.verified), "question_id": str(w.question), "side": "neutral", **over}


def links(admin: psycopg.Connection, w: World) -> list[tuple[str, str, str]]:
    rows = admin.execute(
        "select fact_id, question_id, status from app.fact_question_links where case_id = %s", (w.case,)
    ).fetchall()
    return [(str(r[0]), str(r[1]), r[2]) for r in rows]


def count_points(admin: psycopg.Connection, w: World) -> int:
    row = admin.execute("select count(*) from app.points where case_id = %s", (w.case,)).fetchone()
    assert row is not None
    return int(row[0])


async def test_a_checked_fact_becomes_a_point_and_is_linked_to_the_question(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world.expert)
    made = await client.post(world.url("points/from-fact"), json=body(world))
    assert made.status_code == 201, made.text
    point = made.json()
    assert (point["side"], point["status"], point["origin"]) == ("neutral", "accepted", "expert")
    assert point["fact"]["id"] == str(world.verified)
    assert point["fact"]["page_no"] == 1
    assert made.headers["etag"] == f'"{point["version"]}"'
    assert links(admin, world) == [(str(world.verified), str(world.question), "confirmed")]
    listed = (await client.get(world.url(f"questions/{world.question}/points"))).json()
    assert [p["id"] for p in listed["points"]] == [point["id"]]
    chips = (await client.get(world.url(f"questions/{world.question}/workspace"))).json()["chips"]
    assert [c["fact_id"] for c in chips] == [str(world.verified)]
    audit = admin.execute(
        "select action from app.audit_log where case_id = %s and target = %s", (world.case, f"point:{point['id']}")
    ).fetchall()
    assert [a[0] for a in audit] == ["point.added"]


async def test_already_a_point_for_the_question_is_409(client_for: ClientFor, world: World) -> None:
    client = await client_for(world.expert)
    assert (await client.post(world.url("points/from-fact"), json=body(world))).status_code == 201
    again = await client.post(world.url("points/from-fact"), json=body(world, side="supports_claim"))
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "conflict"


@pytest.mark.parametrize("state", ["suggested", "rejected", "on_unread_page", "unknown"])
async def test_only_a_checked_fact_may_be_a_point(
    client_for: ClientFor, world: World, admin: psycopg.Connection, state: str
) -> None:
    fact = uuid.uuid4() if state == "unknown" else getattr(world, state)
    client = await client_for(world.expert)
    got = await client.post(world.url("points/from-fact"), json=body(world, fact_id=str(fact)))
    assert got.status_code == 422, got.text
    assert got.json()["error"]["fields"] == ["fact_id"]
    assert links(admin, world) == []
    assert count_points(admin, world) == 0


@pytest.mark.parametrize("which", ["side", "question_id"])
async def test_a_side_or_question_that_cannot_be_used_names_its_field(
    client_for: ClientFor, world: World, admin: psycopg.Connection, which: str
) -> None:
    unconfirmed = add_question(admin, world.case, number=2, status="suggested")
    over = {"side": "nonsense"} if which == "side" else {"question_id": str(unconfirmed)}
    client = await client_for(world.expert)
    got = await client.post(world.url("points/from-fact"), json=body(world, **over))
    assert got.status_code == 422, got.text
    assert got.json()["error"]["fields"] == [which]
    assert links(admin, world) == []


@pytest.mark.parametrize("who", ["co_expert", "supervisor", "assistant", "viewer", "outsider"])
async def test_only_the_named_expert(client_for: ClientFor, world: World, admin: psycopg.Connection, who: str) -> None:
    client = await client_for(getattr(world, who))
    got = await client.post(world.url("points/from-fact"), json=body(world))
    assert got.status_code == (404 if who == "outsider" else 403), got.text
    assert count_points(admin, world) == 0


async def test_the_checked_facts_not_on_the_question_are_listed_so_there_is_a_way_in(
    client_for: ClientFor, world: World
) -> None:
    client = await client_for(world.expert)
    url = world.url(f"questions/{world.question}/points")
    before = (await client.get(url)).json()
    assert (before["points"], before["unused"]) == ([], [])
    assert {f["id"] for f in before["unlinked"]} == {str(world.verified), str(world.result)}
    assert (await client.post(world.url("points/from-fact"), json=body(world))).status_code == 201
    after = (await client.get(url)).json()
    assert [f["id"] for f in after["unlinked"]] == [str(world.result)]


async def test_another_cases_fact_and_question_are_both_named_and_nothing_is_written(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads
) -> None:
    """Tenant isolation: ids from another case look like made-up ids, and every bad field is named."""
    other = build(seed, admin, combo, reads)
    client = await client_for(world.expert)
    url = world.url("points/from-fact")
    theirs = {"fact_id": str(other.verified), "question_id": str(other.question)}
    for ids in (theirs, {"fact_id": str(uuid.uuid4()), "question_id": str(uuid.uuid4())}):
        got = await client.post(url, json=body(world, **ids))
        assert got.status_code == 422, got.text
        assert got.json()["error"]["fields"] == ["fact_id", "question_id"]
    one = await client.post(url, json=body(world, fact_id=theirs["fact_id"]))
    assert one.json()["error"]["fields"] == ["fact_id"]
    assert (count_points(admin, world), count_points(admin, other), links(admin, world)) == (0, 0, [])


async def test_an_unchecked_fact_of_this_case_is_told_apart_from_one_that_is_not_in_it(
    client_for: ClientFor, world: World
) -> None:
    client = await client_for(world.expert)
    url = world.url("points/from-fact")
    mine = await client.post(url, json=body(world, fact_id=str(world.suggested)))
    unknown = await client.post(url, json=body(world, fact_id=str(uuid.uuid4())))
    assert (mine.status_code, mine.json()["error"]["code"]) == (422, "not_checked")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (422, "invalid")
