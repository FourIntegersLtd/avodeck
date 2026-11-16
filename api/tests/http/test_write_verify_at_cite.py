"""Flag `verify_at_cite` (decision 0039): a finding is checked at the moment it is cited.

- `GET .../workspace` also returns `suggested`: findings still only suggested, on pages the named expert has
  read (and the person asking has read), each marked `needs_check`. Flag off: none. Unread pages, rejected,
  checked and set-aside facts are never offered (the read log fails closed).
- The server rule is unchanged: citing a finding that is not verified or edited is 422 `not_citable`. The web
  checks it through the reader's `POST .../facts/{id}/verify` and then cites it.
- Only a role with the verification duty can check (`can_check`); anyone else sees the finding and no button.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.db import Database
from tests.fixtures.write.world import PLAN, Reads, World, app_for, build
from tests.support.contracts import add_fact
from tests.support.db import ClientFor
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

FLAG = "verify_at_cite"


def turn_on(seed: Seed, *people: uuid.UUID) -> None:
    """The flag on for these people (a person flag, so no test leaves it on for the next)."""
    for person in people:
        seed.flag(FLAG, "person", person)


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    return build(seed, admin, combo, reads)


async def workspace(client: Any, w: World) -> dict[str, Any]:
    got = await client.get(w.url(f"questions/{w.question}/workspace"))
    assert got.status_code == 200, got.text
    return got.json()  # type: ignore[no-any-return]


async def test_with_the_flag_on_suggested_findings_on_read_pages_are_offered_marked_needs_check(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    turn_on(seed, world.expert)
    on_unread = add_fact(admin, world.case, world.unread_page, status="suggested", value=PLAN)
    got = await workspace(await client_for(world.expert), world)
    offered = {s["fact_id"]: s for s in got["suggested"]}
    assert set(offered) == {str(world.suggested)}  # not rejected, not checked, not on the unread page
    assert str(on_unread) not in offered
    one = offered[str(world.suggested)]
    assert one["needs_check"] is True
    assert (one["value"], one["page_no"], one["page_id"]) == (PLAN, 1, str(world.read_page))
    assert one["word_ids"] == ["w1", "w2"]
    assert one["fact_version"] >= 1
    assert got["can_check"] is True


async def test_with_the_flag_off_nothing_is_offered(client_for: ClientFor, world: World) -> None:
    got = await workspace(await client_for(world.expert), world)
    assert got["suggested"] == []
    assert got["can_check"] is True


async def test_a_finding_on_a_page_the_asker_has_not_read_is_not_offered(
    client_for: ClientFor, world: World, seed: Seed
) -> None:
    turn_on(seed, world.co_expert)
    got = await workspace(await client_for(world.co_expert), world)  # the named expert read page 1; this person did not
    assert got["suggested"] == []
    assert got["can_check"] is False


async def test_without_a_read_log_nothing_is_offered(
    client_for: ClientFor, world: World, seed: Seed, reads: Reads
) -> None:
    turn_on(seed, world.expert)
    reads.rows.clear()
    assert (await workspace(await client_for(world.expert), world))["suggested"] == []


async def test_a_finding_on_a_set_aside_page_is_not_offered(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    turn_on(seed, world.expert)
    admin.execute("update app.pages set quarantined = true where id = %s", (world.read_page,))
    assert (await workspace(await client_for(world.expert), world))["suggested"] == []


async def test_citing_a_suggested_finding_is_still_refused_not_citable(
    client_for: ClientFor, world: World, seed: Seed
) -> None:
    turn_on(seed, world.expert)
    ref = {"fact_id": str(world.suggested), "page_id": str(world.read_page), "quote_verbatim": PLAN}
    saved = await (await client_for(world.expert)).put(
        world.url(f"questions/{world.question}/opinion"),
        json={"body": "Plan [[cite:1]].", "citation_refs": [ref], "view": None, "provisional": False},
        headers={"If-Match": '"0"'},
    )
    assert saved.status_code == 422, saved.text
    assert saved.json()["error"]["reason"] == "not_citable"
