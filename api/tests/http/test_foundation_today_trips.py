# ruff: noqa: F811  (the counting proxy is a fixture imported from the round-trip tests)
"""GET /v1/today costs few network trips, and sharing one savepoint between providers changes nothing else.

The database is a network hop away, so every wait for an answer is felt on the first screen after signing in.
Trips are counted by the byte proxy of `test_foundation_db_round_trips.py`. Providers share one savepoint;
that is safe because they only read, which `test_every_registered_provider_only_reads` proves by running each
in a read-only transaction.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Callable

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard, NeedsYouItem, NeedsYouRegistry, Provider, needs_you
from app.core.db import Database
from tests.repository.test_foundation_db_round_trips import Turns, counted  # noqa: F401
from tests.support.db import ClientFor, scope_for
from tests.support.files import build_app
from tests.support.seed import FIXTURE_PACKS, Seed

pytestmark = pytest.mark.anyio

CASES = 5
REGISTRY = NeedsYouRegistry()


@pytest.fixture
async def api_db(counted: tuple[Callable[..., Database], Turns]) -> AsyncIterator[Database]:
    """The app's pool, through the counting proxy; a statement is cancelled after a second."""
    make, _ = counted
    database = make(statement_timeout_ms=1000)
    await database.open()
    yield database


@pytest.fixture
def turns(counted: tuple[Callable[..., Database], Turns]) -> Turns:
    return counted[1]


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    return build_app(api_db, auth_env, needs_you=REGISTRY)


@pytest.fixture(autouse=True)
def clear_registry() -> None:
    REGISTRY.providers.clear()


@pytest.fixture
def expert(seed: Seed) -> uuid.UUID:
    person = seed.person()
    org = seed.org(kind="personal", members={person: "owner"})
    for _ in range(CASES):
        seed.case(org, person, status="active")
    seed.case(org, person, status="settled")
    return person


def item(name: str, case_id: uuid.UUID, count: int = 0) -> NeedsYouItem:
    return NeedsYouItem(
        kind=name,
        case_id=case_id,
        rank=5,
        label_key="today.needs_you.zz",
        action_key="today.action.open",
        screen="S03",
        count=count,
    )


def reads_once(name: str) -> Provider:
    """A provider that asks the database one question as the person: how many cases they can see."""

    async def provider(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        row = await (await conn.execute("select count(*) from app.cases")).fetchone()
        assert row is not None
        return [item(name, cards[0].case_id, row[0])]

    return provider


def add(*names: str) -> None:
    for name in names:
        REGISTRY.provider(name)(reads_once(name))


async def trips(client: httpx.AsyncClient, turns: Turns) -> tuple[int, httpx.Response]:
    before = turns.count
    resp = await client.get("/v1/today")
    assert resp.status_code == 200, resp.text
    return turns.count - before, resp


def kinds(resp: httpx.Response) -> list[str]:
    return [i["kind"] for i in resp.json()["needs_you"]]


async def test_the_page_itself_takes_six_trips(client_for: ClientFor, expert: uuid.UUID, turns: Turns) -> None:
    client = await client_for(expert)
    cost, resp = await trips(client, turns)
    body = resp.json()
    assert len(body["cases"]) == body["open_count"] == CASES
    assert [o["open_count"] for o in body["organisations"]] == [CASES]
    assert (body["closed_count"], body["due_this_month"], body["last_case_id"]) == (1, 0, None)
    assert body["readiness"]["done_steps"] == 1
    # BEGIN with the session and the request limit (sent together), the timezone, the cards, how far each case is,
    # the five independent questions together (they were five trips), and COMMIT with counting the request (sent
    # together). The limit and the count were a trip each until they joined BEGIN and COMMIT.
    assert cost == 6


async def test_providers_share_one_savepoint(client_for: ClientFor, expert: uuid.UUID, turns: Turns) -> None:
    client = await client_for(expert)
    alone, _ = await trips(client, turns)
    names = [f"zz_{n}" for n in range(12)]
    add(*reversed(names))
    cost, resp = await trips(client, turns)
    assert kinds(resp) == list(reversed(names)), "items of one rank stay in the order the providers registered"
    assert {i["count"] for i in resp.json()["needs_you"]} == {CASES + 1}
    # One question each, and one SAVEPOINT and RELEASE for all of them (it was one pair each: 36).
    assert cost - alone == 12 + 2


async def test_a_provider_failing_in_the_middle_costs_three_trips_and_only_its_own_items(
    client_for: ClientFor, expert: uuid.UUID, turns: Turns, caplog: pytest.LogCaptureFixture
) -> None:
    client = await client_for(expert)
    alone, _ = await trips(client, turns)

    async def broken(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        await conn.execute("select set_config('app.person_id', '', true), set_config('timezone', 'Asia/Tokyo', true)")
        await conn.execute("select 'words from a page'::int")
        return [item("zz_broken", cards[0].case_id)]

    add("zz_a", "zz_b")
    REGISTRY.provider("zz_broken")(broken)
    add("zz_c", "zz_d")
    with caplog.at_level(logging.WARNING):
        cost, resp = await trips(client, turns)
    assert kinds(resp) == ["zz_a", "zz_b", "zz_c", "zz_d"]
    counts = [i["count"] for i in resp.json()["needs_you"]]
    assert counts == [CASES + 1] * 4, "the ones after it still read as the person: its settings went with it"
    logged = [r.getMessage() for r in caplog.records if r.name == "app.today"]
    assert logged == ["needs-you provider zz_broken failed: InvalidTextRepresentation"]
    assert "words from a page" not in caplog.text
    # Six questions, one savepoint and release, and for the failure ROLLBACK TO, RELEASE and a new savepoint.
    assert cost - alone == 6 + 2 + 3


@pytest.mark.parametrize("at", [0, 2])
async def test_a_provider_failing_first_or_last_loses_only_its_own_items(
    client_for: ClientFor, expert: uuid.UUID, at: int
) -> None:
    async def broken(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        await conn.execute("select * from app.no_such_table")
        return []

    names = ["zz_a", "zz_b"]
    names.insert(at, "zz_broken")
    for name in names:
        REGISTRY.provider(name)(broken if name == "zz_broken" else reads_once(name))
    resp = await (await client_for(expert)).get("/v1/today")
    assert resp.status_code == 200, resp.text
    assert kinds(resp) == ["zz_a", "zz_b"]


async def test_a_provider_that_hides_its_own_sql_error_is_the_one_skipped(
    client_for: ClientFor, expert: uuid.UUID, caplog: pytest.LogCaptureFixture
) -> None:
    """The transaction is still broken after it: the next provider must neither take the blame nor lose its items."""

    async def hides(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        try:
            await conn.execute("select * from app.no_such_table")
        except psycopg.Error:
            pass
        return [item("zz_hides", cards[0].case_id)]

    add("zz_a")
    REGISTRY.provider("zz_hides")(hides)
    add("zz_b")
    with caplog.at_level(logging.WARNING):
        resp = await (await client_for(expert)).get("/v1/today")
    assert resp.status_code == 200, resp.text
    assert kinds(resp) == ["zz_a", "zz_b"]
    logged = [r.getMessage() for r in caplog.records if r.name == "app.today"]
    assert logged == ["needs-you provider zz_hides failed: InFailedSqlTransaction"]


async def test_a_lost_connection_ends_the_page_instead_of_trying_for_ever(
    client_for: ClientFor, expert: uuid.UUID, caplog: pytest.LogCaptureFixture
) -> None:
    async def drops(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
        await conn.close()
        raise RuntimeError("zz")

    REGISTRY.provider("zz_drops")(drops)
    add("zz_a", "zz_b")
    client = await client_for(expert)
    with caplog.at_level(logging.WARNING), pytest.raises(psycopg.OperationalError):
        await client.get("/v1/today")
    logged = [r.getMessage().split()[2] for r in caplog.records if r.name == "app.today"]
    assert logged == ["zz_drops", "zz_a", "zz_b"], "each is tried once"


async def test_a_page_question_over_its_time_limit_is_still_busy(
    client_for: ClientFor, expert: uuid.UUID, admin: psycopg.Connection
) -> None:
    """An error inside the batch of five surfaces as it did on its own, and the connection is usable afterwards."""
    client = await client_for(expert)
    with admin.transaction():
        admin.execute("lock table app.signatures in access exclusive mode")  # only the readiness question reads it
        resp = await client.get("/v1/today")
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "busy"
    assert (await client.get("/v1/today")).status_code == 200


async def test_every_registered_provider_only_reads(
    app: FastAPI, seed: Seed, expert: uuid.UUID, api_db: Database, admin: psycopg.Connection
) -> None:
    """Providers share a savepoint, so one that wrote or changed a setting could lose or leak it."""
    assert app and needs_you.providers  # building the app registers every slice's providers
    rows = admin.execute(
        "select id, organisation_id from app.cases where named_expert_id = %s and status = 'active' order by id",
        (expert,),
    ).fetchall()
    cards = [
        CaseCard(
            case_id=case,
            label="zz",
            organisation_id=org,
            organisation_name=None,
            organisation_kind=None,
            status="active",
            stage=None,
            due_date=None,
            party_role=None,
            jurisdiction=FIXTURE_PACKS["jurisdiction"],
            case_type=FIXTURE_PACKS["case_type"],
            specialty=FIXTURE_PACKS["specialty"],
            your_role="named_expert",
            on_hold=False,
        )
        for case, org in rows
    ]
    seed.page(cards[0].case_id, seed.document(cards[0].case_id), 1)
    settings = "select name, setting from pg_settings order by name"
    for name, provider in needs_you.providers.items():
        async with api_db.request(scope_for(expert)) as conn:
            await conn.execute("set transaction read only")
            before = await (await conn.execute(settings)).fetchall()
            await provider(conn, list(cards))  # Postgres refuses any write or row lock here
            assert await (await conn.execute(settings)).fetchall() == before, name
            person = await (await conn.execute("select app.current_person_id()")).fetchone()
            assert person == (expert,), name
