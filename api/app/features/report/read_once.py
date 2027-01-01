"""A connection for one answer that only reads: a question already asked is answered from memory.

The final check's rules each load what they need through the shared contracts (the confirmed focus, the entries, the
piles, the must-read core), so one answer asked the database for the same whole lists several times. `ReadOnce` stands
in for the request's connection while that answer is put together: a `select` (or a `with` that changes nothing) with
the same words and values goes to the database once, and every reader gets all of its rows. Anything else goes through
and forgets what was read, so a change is seen by what is read after it.

For one read-only answer only. Signing reads again after it has waited for a lock, and must not use it.
"""

from __future__ import annotations

import re
from typing import Any

from psycopg import AsyncConnection

_CHANGES = re.compile(r"\b(insert|update|delete|merge)\b", re.IGNORECASE)


def _only_reads(query: str) -> bool:
    """A `with` can hold a change; one that names any is taken for one, so when in doubt the database is asked again."""
    start = query.lstrip().lower()
    return start.startswith("select") or (start.startswith("with") and not _CHANGES.search(query))


class _Rows:
    """The rows of one question, read from the start by whoever asked, and the names of their columns."""

    def __init__(self, rows: list[Any], description: Any = None) -> None:
        self._left = iter(rows)
        self.description = description

    async def fetchone(self) -> Any:
        return next(self._left, None)

    async def fetchall(self) -> list[Any]:
        return list(self._left)


class _Cursor:
    def __init__(self, once: ReadOnce, row_factory: Any) -> None:
        self._once, self._row_factory = once, row_factory
        self._found = _Rows([])

    async def __aenter__(self) -> _Cursor:
        return self

    async def __aexit__(self, *error: object) -> None:
        return None

    @property
    def description(self) -> Any:
        return self._found.description

    async def execute(self, query: str, params: Any = None) -> _Cursor:
        self._found = await self._once.shaped(query, params, self._row_factory)
        return self

    async def fetchone(self) -> Any:
        return await self._found.fetchone()

    async def fetchall(self) -> list[Any]:
        return await self._found.fetchall()


class ReadOnce:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
        self._answers: dict[tuple[str, str, Any], tuple[list[Any], Any]] = {}

    async def execute(self, query: str, params: Any = None) -> Any:
        if not _only_reads(query):
            self._answers.clear()
            return await self._conn.execute(query, params)
        return await self.shaped(query, params, None)

    def cursor(self, *, row_factory: Any = None) -> _Cursor:
        return _Cursor(self, row_factory)

    async def shaped(self, query: str, params: Any, row_factory: Any) -> _Rows:
        key = (query, repr(params), row_factory)
        if key not in self._answers:
            if row_factory is None:
                found = await self._conn.execute(query, params)
                self._answers[key] = (await found.fetchall(), found.description)
            else:
                async with self._conn.cursor(row_factory=row_factory) as cur:
                    await cur.execute(query, params)
                    self._answers[key] = (await cur.fetchall(), cur.description)
        return _Rows(*self._answers[key])
