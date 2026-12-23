"""Before the report is served (U-012): the screens are told, so they can say what has to happen first."""

# ruff: noqa: F811 - pytest fixtures imported from tests.fixtures.trial are used as arguments
from __future__ import annotations

import psycopg
import pytest

from tests.fixtures.trial.fixtures import aconn, app, combo, reads, storage, world  # noqa: F401
from tests.fixtures.trial.world import Reads, World, build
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
