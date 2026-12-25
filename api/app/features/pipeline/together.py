"""Several reads sent to the database at once, so a screen that needs a dozen of them does not wait for a dozen
trips to it. They still run one after another there, on the request's own connection and transaction, so row-level
security and what they see are exactly as if each had been awaited in turn.

Give it only reads that do not depend on each other: none may use another's answer, write anything, or count on
having run before or after another. A statement that fails makes the database skip those sent after it, so nothing
is taken from a group in which a read failed: the failing read's error is raised.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any

import anyio
from psycopg import AsyncConnection, ProgrammingError
from psycopg.errors import PipelineAborted


class Together:
    """Hands out one task for each read; `result()` is ready once the `async with` has ended."""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task[Any]] = []

    def ask[T](self, read: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.ensure_future(read)
        self.tasks.append(task)
        return task


def _skipped(error: BaseException) -> bool:
    """A read that never ran, or lost its answer, because one before it failed: not the reason to report."""
    return isinstance(error, PipelineAborted) or (isinstance(error, ProgrammingError) and error.sqlstate is None)


@asynccontextmanager
async def together(conn: AsyncConnection) -> AsyncIterator[Together]:
    """Reads that do not need each other's answers. Every one has ended when this ends, whatever happened, so none
    uses the connection afterwards. If any failed, the first real error is raised, as if they had been awaited in
    turn (a statement over its time limit is still 503 `busy`)."""
    group = Together()
    async with conn.pipeline():
        try:
            yield group
            if group.tasks:
                await asyncio.wait(group.tasks)
        finally:
            for task in group.tasks:
                task.cancel()  # they have all ended, unless the request itself is being abandoned
            with anyio.CancelScope(shield=True):
                ended = await asyncio.gather(*group.tasks, return_exceptions=True)
        errors = [e for e in ended if isinstance(e, BaseException)]
        if errors:
            raise next((e for e in errors if not _skipped(e)), errors[0])
