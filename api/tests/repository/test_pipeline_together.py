"""Reads sent to the database together: one wait for the bundle summary's dozen, the same answers, the same errors.

Ending early matters as much as speed: whatever fails, no read is still using the request's connection afterwards,
the error raised is the one that happened (not one that was skipped because of it), and the connection goes back
to the pool clean.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import anyio
import httpx
import pytest
from fastapi import FastAPI
from psycopg import AsyncConnection
from psycopg.errors import DivisionByZero

from app.core.contracts import record_entries
from app.core.db import Database, RequestScope
from app.core.errors import PoolBusy
from app.features.pipeline import repo
from app.features.pipeline.router import _foreign, _processing_open
from app.features.pipeline.together import together
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure
from tests.support.auth import APP_ORIGIN, CSRF_HEADER, cookie_header
from tests.support.files import build_app
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
__all__ = ["counted"]  # the fixture

SCOPE = RequestScope(uuid.UUID("00000000-0000-4000-8000-0000000000aa"), (), "r")
FAILED = "select 1 / 0"


async def one(conn: AsyncConnection, sql: str, *more: str) -> list[Any]:
    """The answers to these statements, each asked once the one before is answered."""
    out = []
    for statement in (sql, *more):
        row = await (await conn.execute(statement)).fetchone()
        out.append(row[0] if row else None)
    return out


@pytest.fixture
async def small(api_dsn: str) -> AsyncIterator[Database]:
    database = Database(api_dsn, max_size=1, acquire_timeout=0.5, statement_timeout_ms=300)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def clean(database: Database) -> bool:
    """The pool's only connection is free, outside any transaction, and answers."""
    async with database.request(SCOPE) as conn:
        return await one(conn, "select 7") == [7]


async def test_each_read_gets_its_own_answer(small: Database) -> None:
    async with small.request(SCOPE) as conn:
        async with together(conn) as reads:
            asked = [reads.ask(one(conn, f"select {n}")) for n in range(10)]
            steps = reads.ask(one(conn, "select 'a'", "select 'b'", "select current_setting('app.person_id')"))
        assert [a.result() for a in asked] == [[n] for n in range(10)]
        assert steps.result() == ["a", "b", str(SCOPE.person_id)]
        assert await one(conn, "select 1") == [1]  # the transaction goes on
        async with together(conn):
            pass
    assert await clean(small)


@pytest.mark.parametrize("place", [0, 3, 6])
async def test_the_error_raised_is_the_one_that_happened(small: Database, place: int) -> None:
    tasks: list[asyncio.Task[Any]] = []
    with pytest.raises(DivisionByZero):
        async with small.request(SCOPE) as conn, together(conn) as reads:
            for n in range(7):
                sql = FAILED if n == place else f"select {n}"
                tasks.append(reads.ask(one(conn, sql, "select 'then'")))
    assert all(t.done() for t in tasks)
    assert await clean(small)


async def test_a_read_over_its_time_limit_is_busy(small: Database) -> None:
    with pytest.raises(PoolBusy):
        async with small.request(SCOPE) as conn, together(conn) as reads:
            for sql in ("select 1", "select pg_sleep(2)", "select 2"):
                reads.ask(one(conn, sql))
    assert await clean(small)


async def test_a_client_that_leaves_ends_every_read(api_dsn: str) -> None:
    database = Database(api_dsn, max_size=1, acquire_timeout=5)
    await database.open()
    tasks: list[asyncio.Task[Any]] = []
    try:
        with anyio.move_on_after(0.2) as gone:
            async with database.request(SCOPE) as conn, together(conn) as reads:
                tasks = [reads.ask(one(conn, "select pg_sleep(1)")), reads.ask(one(conn, "select 2"))]
        assert gone.cancelled_caught
        assert all(t.done() for t in tasks)
        assert await clean(database)
    finally:
        await database.close()


async def test_the_bundle_summary_waits_for_the_database_a_few_times_not_a_dozen(
    counted: tuple[Callable[..., Database], Turns],  # noqa: F811
    auth_env: dict[str, str],
    seed: Seed,
) -> None:
    make, turns = counted
    database = make()
    await database.open()
    app: FastAPI = build_app(database, auth_env)
    person = seed.person()
    case = seed.case(seed.org(kind="personal", members={person: "owner"}), person, status="active")
    document = seed.document(case)
    for n in range(1, 4):
        seed.page(case, document, n)
    session = seed.session(person)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"cookie": cookie_header(session), CSRF_HEADER: session.csrf, "origin": APP_ORIGIN},
    ) as client:
        url = f"/v1/cases/{case}/bundle/summary"

        async def look() -> None:
            got = await client.get(url)
            assert got.status_code == 200, got.text
            assert got.json()["pages"] == 3

        await look()
        overhead = 5  # the trips every case route makes for the session, access, COMMIT and the count
        assert await measure(turns, look) <= overhead + 3

    # The same reads in turn, on the same rows, for what "a dozen" means.
    async def in_turn() -> None:
        async with database.request(RequestScope(person, (), "r")) as conn:
            for read in (
                repo.source_counts,
                repo.summary_counts,
                repo.documents,
                repo.quarantines,
                _foreign,
                record_entries.retryable_unread_pages,
                repo.no_fact_pages,
                repo.straightened_count,
                repo.exhibits,
                repo.split_count,
                repo.retry_progress,
                repo.unread_page_numbers,
                _processing_open,
            ):
                await read(conn, case)

    assert await measure(turns, in_turn) >= 13


@pytest.mark.parametrize("place", [0, 2, 4])
async def test_a_read_that_fails_in_the_code_surfaces_and_does_not_hide_the_others(small: Database, place: int) -> None:
    """The failing read's own error is raised, and every other read still has its answer."""

    async def broken(conn: AsyncConnection) -> list[Any]:
        await one(conn, "select 1")
        raise LookupError("this read failed")

    tasks: list[asyncio.Task[Any]] = []
    with pytest.raises(LookupError, match="this read failed"):
        async with small.request(SCOPE) as conn, together(conn) as reads:
            for n in range(5):
                tasks.append(reads.ask(broken(conn) if n == place else one(conn, f"select {n}")))
    assert [t.result() for i, t in enumerate(tasks) if i != place] == [[n] for n in range(5) if n != place]
    assert await clean(small)

