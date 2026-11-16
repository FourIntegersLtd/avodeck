"""Flag `verify_at_cite` (decision 0039): a finding is checked at the moment it is cited.

- `GET .../workspace` also returns `suggested`: findings still only suggested, on pages the named expert has
  read (and the person asking has read), each marked `needs_check`. Flag off: none. Unread pages, rejected,
  checked and set-aside facts are never offered (the read log fails closed).
- The server rule is unchanged: citing a finding that is not verified or edited is 422 `not_citable`. The web
  checks it through the reader's `POST .../facts/{id}/verify` and then cites it.
- Only a role with the verification duty can check (`can_check`); anyone else sees the finding and no button.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.write.services import configure
from tests.fixtures.stub_facts import load_stub_facts
from tests.fixtures.write.world import PLAN, Reads, World, app_for, build
from tests.support.contracts import add_fact, add_question
from tests.support.db import ClientFor
from tests.support.packs import BOTH, LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

FLAG = "verify_at_cite"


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
    seed.flag(FLAG, "global")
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
    assert {c["fact_id"] for c in got["chips"]} == {str(world.verified), str(world.result)}  # chips as before


async def test_with_the_flag_off_nothing_is_offered(client_for: ClientFor, world: World) -> None:
    got = await workspace(await client_for(world.expert), world)
    assert got["suggested"] == []
    assert got["can_check"] is True


async def test_a_finding_on_a_page_the_asker_has_not_read_is_not_offered(
    client_for: ClientFor, world: World, seed: Seed
) -> None:
    seed.flag(FLAG, "global")
    got = await workspace(await client_for(world.co_expert), world)  # the named expert read page 1; this person did not
    assert got["suggested"] == []
    assert got["can_check"] is False


async def test_without_a_read_log_nothing_is_offered(
    client_for: ClientFor, world: World, seed: Seed, reads: Reads
) -> None:
    seed.flag(FLAG, "global")
    reads.rows.clear()
    assert (await workspace(await client_for(world.expert), world))["suggested"] == []


async def test_a_finding_on_a_set_aside_page_is_not_offered(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    seed.flag(FLAG, "global")
    admin.execute("update app.pages set quarantined = true where id = %s", (world.read_page,))
    assert (await workspace(await client_for(world.expert), world))["suggested"] == []


async def test_citing_a_suggested_finding_is_still_refused_not_citable(
    client_for: ClientFor, world: World, seed: Seed
) -> None:
    seed.flag(FLAG, "global")
    ref = {"fact_id": str(world.suggested), "page_id": str(world.read_page), "quote_verbatim": PLAN}
    saved = await (await client_for(world.expert)).put(
        world.url(f"questions/{world.question}/opinion"),
        json={"body": "Plan [[cite:1]].", "citation_refs": [ref], "view": None, "provisional": False},
        headers={"If-Match": '"0"'},
    )
    assert saved.status_code == 422, saved.text
    assert saved.json()["error"]["code"] == "not_citable"


# The whole path through the reader's own route, on a real page with words.
CRYPTO = CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture
def real_app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    from tests.support.files import build_app

    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


async def test_verify_then_cite_succeeds_and_a_role_without_the_duty_cannot_verify(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: ClientFor,
    real_app: FastAPI,
) -> None:
    configure(None)
    expert, helper = seed.person(), seed.person()
    org = seed.org(kind="team", members={expert: "expert", helper: "assistant"})
    case = seed.case(org, expert, status="active", members={helper: "assistant"}, packs=LAUNCH.case_row())
    seed.flag(FLAG, "global")
    page = (await load_stub_facts(aconn, case, pages=[118], crypto=CRYPTO))[118].page_id
    question = add_question(admin, case, status="confirmed")
    client = await client_for(expert)
    base = f"/v1/cases/{case}"
    assert (await client.post(f"{base}/pages/118/read", json={"dwell_seconds": 20})).status_code == 200
    facts = (await client.get(f"{base}/pages/118/facts")).json()["facts"]
    fact = next(f for f in facts if f["value"] and f["word_ids"])

    got = (await client.get(f"{base}/questions/{question}/workspace")).json()
    assert fact["id"] in {s["fact_id"] for s in got["suggested"]}

    def opinion() -> dict[str, Any]:
        ref = {"fact_id": fact["id"], "page_id": str(page), "quote_verbatim": fact["value"]}
        return {"body": "As recorded [[cite:1]].", "citation_refs": [ref], "view": None, "provisional": False}

    put = f"{base}/questions/{question}/opinion"
    refused = await client.put(put, json=opinion(), headers={"If-Match": '"0"'})
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "not_citable")

    other = await client_for(helper)
    no = await other.post(
        f"{base}/facts/{fact['id']}/verify", json={"action": "correct"}, headers={"if-match": etag(fact["version"])}
    )
    assert no.status_code in (403, 404)

    done = await client.post(
        f"{base}/facts/{fact['id']}/verify", json={"action": "correct"}, headers={"if-match": etag(fact["version"])}
    )
    assert done.status_code == 200, done.text
    after = (await client.get(f"{base}/questions/{question}/workspace")).json()
    assert fact["id"] not in {s["fact_id"] for s in after["suggested"]}
    saved = await client.put(put, json=opinion(), headers={"If-Match": '"0"'})
    assert saved.status_code == 200, saved.text
