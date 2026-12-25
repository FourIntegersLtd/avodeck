"""Today asks every slice for its items inside one savepoint, not one each (each cost two trips to the database).

A provider that fails is still skipped alone: what it did is undone, the items already found are kept, and the
ones after it still run.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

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
