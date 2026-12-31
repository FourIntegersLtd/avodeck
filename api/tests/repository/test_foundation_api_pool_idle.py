"""With a minimum of 0 the pool closes every connection once idle, and the next request opens one again: it
may wait longer than a request on a warm pool, which still fails fast (503 `busy`, F53)."""

from __future__ import annotations

import asyncio

import pytest

from app.core.db import Database
from app.core.errors import PoolBusy

pytestmark = pytest.mark.anyio


async def _ask(database: Database) -> None:
    async with database.anonymous() as conn:
        await conn.execute("select 1")


async def _until_empty(database: Database) -> None:
    async with asyncio.timeout(20):
        while database.pool_stats()["pool_size"]:
            await asyncio.sleep(0.2)


async def test_an_idle_pool_closes_every_connection_and_the_next_request_still_succeeds(api_dsn: str) -> None:
    # A wait far shorter than opening a connection takes: only the cold wait can let these through.
    database = Database(api_dsn, min_size=0, max_size=3, max_idle=0.5, acquire_timeout=0.001)
    await database.open()
    try:
        await _until_empty(database)

        await asyncio.gather(_ask(database), _ask(database), _ask(database))  # a page load's requests at once

        await _until_empty(database)  # every one of them is closed again
        await _ask(database)
        assert database.pool_stats()["pool_size"] >= 1
    finally:
        await database.close()


async def test_a_warm_pool_still_fails_fast_when_busy(api_dsn: str) -> None:
    database = Database(api_dsn, min_size=0, max_size=1, max_idle=600, acquire_timeout=0.2)
    await database.open()
    try:
        async with database.anonymous(), asyncio.timeout(3):
            with pytest.raises(PoolBusy):
                await _ask(database)
    finally:
        await database.close()
