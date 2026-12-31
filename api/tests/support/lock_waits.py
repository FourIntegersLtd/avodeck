"""Waits until a call is either done or queued behind a database lock, so a lock-order test looks at the right
moment however slow the machine is."""

from __future__ import annotations

import asyncio
from typing import Any

import psycopg

_WAITING = (
    "select exists (select 1 from pg_stat_activity where datname = current_database()"
    " and wait_event_type = 'Lock' and pid <> pg_backend_pid())"
)


async def queued_behind_a_lock(running: asyncio.Task[Any], admin_dsn: str, seconds: float = 30) -> bool:
    """True once a session of this database waits for a lock while `running` has not ended."""
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as look:
        async with asyncio.timeout(seconds):
            while not running.done():
                row = await (await look.execute(_WAITING)).fetchone()
                if row and row[0]:
                    return True
                await asyncio.sleep(0.02)
    return False
