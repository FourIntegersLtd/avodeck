"""Before the report is served (U-012): the screens are told, so they can say what has to happen first."""

# ruff: noqa: F811 - pytest fixtures imported from tests.fixtures.trial are used as arguments
from __future__ import annotations

import psycopg
import pytest

from tests.fixtures.trial.fixtures import aconn, app, combo, reads, storage, world  # noqa: F401
from tests.fixtures.trial.world import DISCUSSION, Reads, World, build, meeting_type
from tests.support.db import ClientFor
from tests.support.packs import Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def unserved(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, reads: Reads, combo: Combo
) -> World:
    return await build(seed, admin, aconn, combo, reads, words=False)


async def test_the_trial_pack_screen_is_told_the_report_is_not_served(client_for: ClientFor, unserved: World) -> None:
    resp = await (await client_for(unserved.expert)).get(unserved.url("trial-pack/latest"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["served"] is False


async def test_the_trial_pack_screen_is_told_the_report_is_served(client_for: ClientFor, world: World) -> None:
    resp = await (await client_for(world.expert)).get(world.url("trial-pack/latest"))
    assert resp.json()["served"] is True


async def test_a_discussion_cannot_be_set_up_before_the_report_is_served(
    client_for: ClientFor, unserved: World
) -> None:
    client = await client_for(unserved.expert)
    body = {"type": meeting_type(unserved.combo)["key"], "discussion_on": DISCUSSION.isoformat()}
    resp = await client.post(unserved.url("expert-meetings"), json=body)
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "not_served"
    listed = (await client.get(unserved.url("expert-meetings"))).json()
    assert listed["meetings"] == [] and listed["served"] is False


async def test_a_court_bundle_cannot_be_added_before_the_report_is_served(
    client_for: ClientFor, unserved: World
) -> None:
    client = await client_for(unserved.expert)
    resp = await client.post(
        unserved.url("court-bundles"), content=b"%PDF-1", headers={"content-type": "application/pdf"}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "not_served"


async def test_the_statement_screen_is_told_the_report_is_served(client_for: ClientFor, world: World) -> None:
    resp = await (await client_for(world.expert)).get(world.url("expert-meetings"))
    assert resp.json()["served"] is True


async def test_the_send_by_caption_gives_both_of_the_packs_periods(
    client_for: ClientFor, world: World, combo: Combo
) -> None:
    body = {"type": meeting_type(combo)["key"], "discussion_on": DISCUSSION.isoformat()}
    resp = await (await client_for(world.expert)).post(world.url("expert-meetings"), json=body)
    assert resp.status_code == 201, resp.text
    made = resp.json()
    assert made["send_caption"] == f"{made['sign_rule_phrase']}, then {made['send_rule_phrase']}"
