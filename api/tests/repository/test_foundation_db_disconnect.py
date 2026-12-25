"""A client that goes away while the request's COMMIT is on the wire (`Database.session_request` sends it together
with the closing count) leaves the transaction either committed or rolled back, never half done, and the pooled
connection idle and usable. The disconnect reaches the request as a cancellation: by an anyio scope (the middleware's
task group) or by `Task.cancel()` (the server shutting down).

The cancellation is made the moment a proxy between the pool and Postgres sees the COMMIT leave; the proxy holds
the answer back, so it arrives while the COMMIT is in flight.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import timedelta

import anyio
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.pq import PipelineStatus, TransactionStatus

from app.core.db import Database
from tests.repository.test_foundation_db_round_trips import _pipe

pytestmark = pytest.mark.anyio

LATENCY = 0.2
CLOSING = [("BEGIN", ()), ("insert into zz_probe values ('counted')", ()), ("COMMIT", ())]
LOOKUP = ("no-such-token", timedelta(minutes=30), timedelta(hours=12), False)


class Watch:
    """Calls `leaves` once, when the client first sends a COMMIT after `arm()`."""

    def __init__(self) -> None:
        self.leaves: Callable[[], object] | None = None

    def client(self, data: bytes) -> None:
        if self.leaves is not None and b"COMMIT" in data:
            leaves, self.leaves = self.leaves, None
            asyncio.get_running_loop().call_later(LATENCY / 4, leaves)

    def server(self, data: bytes) -> None:
        pass


@pytest.fixture
async def watched(api_dsn: str) -> AsyncIterator[tuple[Database, Watch]]:
    params = conninfo_to_dict(api_dsn)
    host, port = str(params.get("host") or "127.0.0.1"), int(params.get("port") or 5432)
    watch = Watch()
    tasks: set[asyncio.Task[None]] = set()

    async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
        server_r, server_w = await asyncio.open_connection(host, port)
        for task in (_pipe(client_r, server_w, watch.client), _pipe(server_r, client_w, watch.server, LATENCY)):
            tasks.add(asyncio.ensure_future(task))

    proxy = await asyncio.start_server(handle, "127.0.0.1", 0)
    dsn = make_conninfo(api_dsn, host="127.0.0.1", port=str(proxy.sockets[0].getsockname()[1]))
    database = Database(dsn, min_size=1, max_size=1)
    await database.open()
    try:
        yield database, watch
    finally:
        await database.close()
        for task in tasks:
            task.cancel()
        proxy.close()


async def request(db: Database, watch: Watch, leaves: Callable[[], object]) -> None:
    async with db.session_request(LOOKUP, "req-gone-1", closing=lambda: CLOSING) as (conn, _):
        await conn.execute("insert into zz_probe values ('request')")
        watch.leaves = leaves  # the next COMMIT is the request's


async def make_probe(db: Database) -> int:
    async with db.anonymous() as conn:
        await conn.execute("drop table if exists zz_probe")
        await conn.execute("create temp table zz_probe (what text)")
        return conn.info.backend_pid


async def left_clean(db: Database, pid: int, *, may_replace: bool = False) -> set[str] | None:
    """The pool's connection is idle, out of pipeline mode and usable; what it holds was committed. None when a
    broken one was thrown away and replaced (`may_replace`): the server has then ended its transaction itself."""
    with anyio.fail_after(10):
        async with db._pool.connection() as conn:  # noqa: SLF001 - the pool's own connection, as it was left
            assert not conn.closed
            assert conn.info.transaction_status == TransactionStatus.IDLE
            assert conn.pgconn.pipeline_status == PipelineStatus.OFF
            if conn.info.backend_pid != pid:
                assert may_replace, "the connection was replaced"
                return None
            cur = await conn.execute("select what from zz_probe")
            return {str(row[0]) for row in await cur.fetchall()}


async def test_a_scope_cancelled_while_the_commit_is_in_flight(watched: tuple[Database, Watch]) -> None:
    db, watch = watched
    pid = await make_probe(db)
    with anyio.CancelScope() as scope:
        await request(db, watch, scope.cancel)
        await anyio.sleep(0)  # a cancellation held off by the shield lands here
    assert watch.leaves is None and scope.cancel_called, "the client left while the COMMIT was in flight"
    assert await left_clean(db, pid) == {"request", "counted"}, "shielded: saved and counted"


@pytest.mark.parametrize("times", [1, 2])
async def test_a_task_cancelled_while_the_commit_is_in_flight(watched: tuple[Database, Watch], times: int) -> None:
    db, watch = watched
    pid = await make_probe(db)
    task: asyncio.Task[None]

    def leave() -> None:
        task.cancel()
        if times == 2:
            asyncio.get_running_loop().call_later(LATENCY / 4, task.cancel)

    task = asyncio.create_task(request(db, watch, leave))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert watch.leaves is None, "the client left while the COMMIT was in flight"
    # cancelled a second time while psycopg is still stopping the query, the connection is beyond saving and dropped
    found = await left_clean(db, pid, may_replace=times == 2)
    assert found in (None, set(), {"request"}, {"request", "counted"}), found
    assert db.pool_stats()["pool_size"] == 1
