"""Today asks every slice for its items inside one savepoint, not one each (each cost two trips to the database).

A provider that fails is still skipped alone: what it did is undone, the items already found are kept, and the
ones after it still run.
"""

from __future__ import annotations

import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import suppress

import httpx
import pytest
from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard, NeedsYouItem, NeedsYouRegistry
from app.core.db import Database
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure
from tests.support.auth import APP_ORIGIN, CSRF_HEADER, cookie_header
from tests.support.files import build_app
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
__all__ = ["counted"]  # the fixture


def registry_of(*providers: tuple[str, str | None]) -> NeedsYouRegistry:
    """Made-up providers, each one statement long; one with SQL that cannot run fails."""
    registry = NeedsYouRegistry()
    for name, sql in providers:

        @registry.provider(name)
        async def provider(
            conn: AsyncConnection, cards: list[CaseCard], name: str = name, sql: str | None = sql
        ) -> list[NeedsYouItem]:
            if sql is not None:
                await conn.execute(sql)
            return [
                NeedsYouItem(
                    kind=name,
                    case_id=cards[0].case_id,
                    rank=1,
                    label_key=f"today.needs_you.{name}",
                    action_key="today.action.open",
                    screen="S03",
                )
            ]

    return registry


@pytest.fixture
async def client(
    counted: tuple[Callable[..., Database], Turns],  # noqa: F811
    auth_env: dict[str, str],
    seed: Seed,
) -> AsyncIterator[tuple[httpx.AsyncClient, Turns, Callable[[NeedsYouRegistry], None]]]:
    make, turns = counted
    database = make()
    await database.open()
    app = build_app(database, auth_env)
    person = seed.person()
    seed.case(seed.org(kind="personal", members={person: "owner"}), person, status="active")
    session = seed.session(person)

    def use(registry: NeedsYouRegistry) -> None:
        app.state.needs_you = registry

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"cookie": cookie_header(session), CSRF_HEADER: session.csrf, "origin": APP_ORIGIN},
    ) as c:
        yield c, turns, use


Client = tuple[httpx.AsyncClient, Turns, Callable[[NeedsYouRegistry], None]]


async def kinds(client: httpx.AsyncClient) -> list[str]:
    got = await client.get("/v1/today")
    assert got.status_code == 200, got.text
    return [i["kind"] for i in got.json()["needs_you"]]


async def test_more_providers_cost_no_more_savepoints(client: Client) -> None:
    http, turns, use = client

    async def look() -> None:
        await kinds(http)

    use(registry_of(("zz_a", None)))
    await look()
    one = await measure(turns, look)
    use(registry_of(*((f"zz_{n}", None) for n in "abcdef")))
    assert await measure(turns, look) == one


async def test_a_failure_in_the_middle_costs_only_its_own_items(client: Client) -> None:
    http, _, use = client
    fine, broken = "select 1", "select * from app.no_such_table"
    use(registry_of(("zz_a", fine), ("zz_b", broken), ("zz_c", fine), ("zz_d", broken), ("zz_e", fine)))
    assert await kinds(http) == ["zz_a", "zz_c", "zz_e"]
    use(registry_of(("zz_a", broken), ("zz_b", broken)))
    assert await kinds(http) == []


@pytest.mark.parametrize("last", [False, True])
async def test_a_connection_lost_half_way_ends_the_request(
    api_db: Database, auth_env: dict[str, str], seed: Seed, last: bool
) -> None:
    """No savepoint can be opened on a lost connection: Today must fail at once, never go on asking for one."""
    asked: list[str] = []
    registry = NeedsYouRegistry()

    @registry.provider("zz_lost")
    async def lost(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        asked.append("zz_lost")
        socket.socket(fileno=os.dup(conn.fileno())).shutdown(socket.SHUT_RDWR)
        await conn.execute("select 1")
        return []

    if not last:

        @registry.provider("zz_next")
        async def after(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
            asked.append("zz_next")
            return []

    app = build_app(api_db, auth_env)
    app.state.needs_you = registry
    person = seed.person()
    seed.case(seed.org(kind="personal", members={person: "owner"}), person, status="active")
    session = seed.session(person)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://test",
        headers={"cookie": cookie_header(session), CSRF_HEADER: session.csrf, "origin": APP_ORIGIN},
    ) as http:
        got = await http.get("/v1/today")
        assert got.status_code >= 500
        assert asked == ["zz_lost"]
        app.state.needs_you = NeedsYouRegistry()
        assert (await http.get("/v1/today")).status_code == 200  # the pool gave a new connection


async def test_a_provider_that_hides_its_own_failure_is_the_one_skipped(client: Client) -> None:
    http, _, use = client
    registry = registry_of(("zz_a", "select 1"))

    @registry.provider("zz_hides")
    async def hides(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        with suppress(Exception):
            await conn.execute("select * from app.no_such_table")
        return []

    registry.providers.update(registry_of(("zz_c", "select 1")).providers)
    use(registry)
    assert await kinds(http) == ["zz_a", "zz_c"]
