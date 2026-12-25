"""What a signed-in request costs around the route's own work: two round trips, not four.

The look at the person's request count goes out with the session lookup, and the count itself with the request's
COMMIT (still a transaction of its own). A COMMIT that fails is still an error and the request is still counted;
a count that fails never turns a saved change into an error.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import suppress
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.errors import UniqueViolation

from app.core import rate_limits
from app.core.auth import session as sessions
from app.core.db import Database, OpeningRead
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure
from tests.support.auth import APP_ORIGIN, CSRF_HEADER, cookie_header
from tests.support.files import build_app
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
__all__ = ["counted"]  # the fixture

ENDPOINT = "GET /v1/zz-made-up"


@pytest.fixture
async def one(api_dsn: str) -> AsyncIterator[Database]:
    database = Database(api_dsn, max_size=1, acquire_timeout=0.5)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def hits(admin: psycopg.Connection, person: uuid.UUID) -> int:
    row = admin.execute(
        "select coalesce(sum(hits), 0) from app.rate_limit_hits where person_id = %s", (person,)
    ).fetchone()
    assert row is not None
    return int(row[0])


def scope_of(one: Database, seed: Seed, person: uuid.UUID, statements: Sequence[Any] | None = None) -> Any:
    session = seed.session(person)
    made = rate_limits.counting(person, ENDPOINT) if statements is None else list(statements)
    return one.session_request(sessions.resolve_args(session.token, touch=False), "r", None, lambda: made)


async def test_a_request_costs_two_trips_around_its_own_work(
    counted: tuple[Callable[..., Database], Turns],  # noqa: F811
    auth_env: dict[str, str],
    seed: Seed,
    admin: psycopg.Connection,
) -> None:
    make, turns = counted
    database = make()
    await database.open()
    app = build_app(database, auth_env)
    person = seed.person()
    session = seed.session(person)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"cookie": cookie_header(session), CSRF_HEADER: session.csrf, "origin": APP_ORIGIN},
    ) as client:

        async def me() -> None:
            assert (await client.get("/v1/me")).status_code == 200

        app.state.api_rate_per_minute = 0
        await me()
        unlimited = await measure(turns, me)
        app.state.api_rate_per_minute = 100
        assert await measure(turns, me) == unlimited  # looking and counting add no trip (they were one each)
    assert hits(admin, person) == 1


async def test_the_opening_read_acts_as_the_signed_in_person(one: Database, seed: Seed) -> None:
    from datetime import timedelta

    person = seed.person()
    for session, who in ((seed.session(person), person), (seed.session(person, idle=timedelta(minutes=31)), None)):
        read = OpeningRead("select app.current_person_id()")
        async with one.session_request(sessions.resolve_args(session.token, touch=False), "r", read):
            assert read.row == (who,)


async def test_a_commit_that_fails_is_raised_and_the_request_is_still_counted(
    one: Database, seed: Seed, admin: psycopg.Connection
) -> None:
    person = seed.person()
    with pytest.raises(UniqueViolation):
        async with scope_of(one, seed, person) as (conn, _):
            await conn.execute("create temp table zz_late (n int unique deferrable initially deferred) on commit drop")
            await conn.execute("insert into zz_late values (1), (1)")
    assert hits(admin, person) == 1
    async with one.anonymous() as conn:  # the only connection is usable and clean
        cur = await conn.execute("select to_regclass('pg_temp.zz_late'), app.current_person_id()")
        assert await cur.fetchone() == (None, None)


async def test_a_count_that_fails_keeps_the_saved_change_and_says_nothing(
    one: Database, seed: Seed, admin: psycopg.Connection
) -> None:
    person = seed.person()
    broken = [("BEGIN", ()), ("select 1 / 0", ()), ("COMMIT", ())]
    async with scope_of(one, seed, person, broken) as (conn, _):
        await conn.execute("update app.people set timezone = 'Europe/Paris' where id = %s", (person,))
    assert admin.execute("select timezone from app.people where id = %s", (person,)).fetchone() == ("Europe/Paris",)
    async with one.anonymous() as conn:
        assert await (await conn.execute("select app.current_person_id()")).fetchone() == (None,)


async def test_a_request_is_counted_once_however_it_ends(one: Database, seed: Seed, admin: psycopg.Connection) -> None:
    saved, failed, released = seed.person(), seed.person(), seed.person()
    async with scope_of(one, seed, saved):
        pass
    with pytest.raises(LookupError):
        async with scope_of(one, seed, failed):
            raise LookupError
    async with scope_of(one, seed, released) as (conn, _):
        await one.release(conn)
    assert [hits(admin, p) for p in (saved, failed, released)] == [1, 1, 1]


async def test_a_client_that_leaves_is_still_counted_and_its_work_undone(
    one: Database, seed: Seed, admin: psycopg.Connection
) -> None:
    import anyio

    person = seed.person()
    with anyio.CancelScope() as gone:
        async with scope_of(one, seed, person) as (conn, _):
            await conn.execute("update app.people set timezone = 'Europe/Paris' where id = %s", (person,))
            gone.cancel()
            await anyio.sleep(1)
    assert gone.cancelled_caught
    assert hits(admin, person) == 1
    assert admin.execute("select timezone from app.people where id = %s", (person,)).fetchone() != ("Europe/Paris",)


async def test_a_change_the_database_said_it_saved_is_saved_though_the_connection_is_lost_while_counting(
    api_dsn: str, seed: Seed, admin: psycopg.Connection
) -> None:
    """The database tells of the COMMIT at once, not after the count, so losing the connection meanwhile is no
    error: the person must not be told a saved change failed and make it again."""
    params = conninfo_to_dict(api_dsn)
    writers: list[asyncio.StreamWriter] = []

    async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(ConnectionError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        writer.close()

    async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
        server_r, server_w = await asyncio.open_connection(str(params["host"]), int(str(params["port"])))
        writers.extend((client_w, server_w))
        await asyncio.gather(pipe(client_r, server_w), pipe(server_r, client_w))

    proxy = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = proxy.sockets[0].getsockname()[1]
    database = Database(make_conninfo(api_dsn, host="127.0.0.1", port=str(port)), max_size=1, min_size=1)
    await database.open()
    person = seed.person()

    async def cut() -> None:
        await asyncio.sleep(0.5)
        for writer in writers:
            writer.close()

    slow = [("BEGIN", ()), ("select pg_sleep(1.5)", ()), ("COMMIT", ())]
    try:
        async with scope_of(database, seed, person, slow) as (conn, _):
            await conn.execute("update app.people set timezone = 'Europe/Paris' where id = %s", (person,))
            cutting = asyncio.create_task(cut())
        await cutting
    finally:
        await database.close()
        proxy.close()
    assert admin.execute("select timezone from app.people where id = %s", (person,)).fetchone() == ("Europe/Paris",)
