"""Taking a decision back on a fact that has since gained something to resolve (ADR 0049 rule 4).

Undoing "Not right", or putting a set-aside page back, returns the fact to the checked status it had. It still
needs resolving, so it is still not citable.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts.facts import citable_facts
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.reader.log import ReaderPageReadLog
from tests.fixtures.stub_facts import load_stub_facts
from tests.support.db import scope_for
from tests.support.packs import LAUNCH
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    from tests.support.files import build_app

    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def world(seed: Seed, aconn: psycopg.AsyncConnection, client_for: Any) -> dict[str, Any]:
    expert = seed.person()
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row()
    )
    loaded = await load_stub_facts(aconn, case, pages=[118], crypto=CRYPTO)
    client = await client_for(expert)
    read = await client.post(f"/v1/cases/{case}/pages/118/read", json=read_body(case, 118, 20))
    assert read.status_code == 200
    return {"case": case, "expert": expert, "page": loaded[118].page_id, "client": client}


async def fact_of(w: dict[str, Any], fact_id: str | None = None) -> dict[str, Any]:
    response = await w["client"].get(f"/v1/cases/{w['case']}/pages/118/facts")
    assert response.status_code == 200
    found = [f for f in response.json()["facts"] if fact_id is None or f["id"] == fact_id]
    return found[0]  # type: ignore[no-any-return]


async def act(w: dict[str, Any], fact: dict[str, Any], what: str, **body: Any) -> httpx.Response:
    return await w["client"].post(  # type: ignore[no-any-return]
        f"/v1/cases/{w['case']}/facts/{fact['id']}/{what}", json=body, headers={"if-match": etag(fact["version"])}
    )


async def checked_then_held(admin: psycopg.Connection, w: dict[str, Any], item: str) -> str:
    """A fact the expert marked correct, on which the system has since found something to resolve."""
    fact = await fact_of(w)
    assert (await act(w, fact, "verify", action="correct")).status_code == 200
    admin.execute("update app.facts set needs_resolution = array[%s] where id = %s", (item, fact["id"]))
    return str(fact["id"])


def stored(admin: psycopg.Connection, fact_id: str) -> tuple[Any, ...]:
    row = admin.execute("select status, needs_resolution from app.facts where id = %s", (fact_id,)).fetchone()
    assert row is not None
    return tuple(row)


async def citable(api_db: Database, w: dict[str, Any]) -> list[str]:
    async with api_db.request(scope_for(w["expert"])) as conn:
        return [str(f.id) for f in await citable_facts(conn, w["case"], ReaderPageReadLog(), CRYPTO)]


@pytest.mark.parametrize("item", ["conflict", "late"])
async def test_undoing_not_right_puts_the_check_back_and_the_fact_stays_uncitable(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any], item: str
) -> None:
    fact_id = await checked_then_held(admin, world, item)
    rejected = await act(world, await fact_of(world, fact_id), "verify", action="not_right")
    assert rejected.status_code == 200
    undone = await act(world, await fact_of(world, fact_id), "undo")
    assert undone.status_code == 200, undone.status_code
    assert stored(admin, fact_id) == ("verified", [item])
    assert fact_id not in await citable(api_db, world)


@pytest.mark.parametrize("item", ["conflict", "late"])
async def test_putting_a_set_aside_page_back_keeps_its_held_fact_uncitable(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any], item: str
) -> None:
    fact_id = await checked_then_held(admin, world, item)
    page = f"/v1/cases/{world['case']}/pages/{world['page']}/quarantine"
    assert (await world["client"].post(page, json={"reason": "other_name"})).status_code == 200
    undone = await world["client"].delete(page)
    assert undone.status_code == 200, undone.status_code
    assert stored(admin, fact_id) == ("verified", [item])
    assert fact_id not in await citable(api_db, world)


async def test_a_rejected_suggestion_with_something_to_resolve_cannot_be_brought_back_as_checked(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any]
) -> None:
    fact = await fact_of(world)
    admin.execute("update app.facts set needs_resolution = '{conflict}' where id = %s", (fact["id"],))
    assert (await act(world, await fact_of(world, fact["id"]), "verify", action="not_right")).status_code == 200
    with pytest.raises(psycopg.Error) as err:
        async with api_db.request(scope_for(world["expert"])) as conn:
            await conn.execute("update app.facts set status = 'verified' where id = %s", (uuid.UUID(fact["id"]),))
    assert err.value.sqlstate == "AV409"
    undone = await act(world, await fact_of(world, fact["id"]), "undo")
    assert undone.status_code == 200 and stored(admin, fact["id"]) == ("suggested", ["conflict"])
