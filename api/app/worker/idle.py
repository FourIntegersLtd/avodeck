"""A worker that goes quiet when there is nothing to do (`WORKER_IDLE_SECONDS`), so Railway Serverless can put the
service to sleep: it sleeps a service that sends nothing for about 10 minutes and wakes it on an inbound request.

Quiet means every database connection is closed: no queue polling, heartbeats, housekeeping or key listener. The
process stays up and listens on `PORT`; any request opens everything again. Nothing in the request is used.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

ANSWER = b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
READ_TIMEOUT_S = 5.0


class WakeListener:
    """Answers any request with 204 and sets `wake`. `host` None binds IPv4 and IPv6 (Railway's private network)."""

    def __init__(self, port: int, wake: asyncio.Event, host: str | None = None) -> None:
        self.port = port
        self.host = host
        self.wake = wake
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._answer, host=self.host, port=self.port)

    def port_for(self, host: str) -> int:
        """The port listened on for `host`'s address family (with port 0 each family gets its own)."""
        assert self._server is not None
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        return next(int(s.getsockname()[1]) for s in self._server.sockets if s.family == family)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.wake.set()
        try:
            async with asyncio.timeout(READ_TIMEOUT_S):
                await reader.readuntil(b"\r\n\r\n")
                writer.write(ANSWER)
                await writer.drain()
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass  # a probe that sent nothing still woke us
        finally:
            writer.close()


@dataclass(frozen=True)
class Awake:
    """An open worker: its run, and whether there is anything left for any worker to do."""

    running: asyncio.Future[Any]
    has_work: Callable[[], Awaitable[bool]]


async def sleep_when_idle(
    session: Callable[[], AbstractAsyncContextManager[Awake]],
    *,
    wake: asyncio.Event,
    stop: asyncio.Event,
    idle_seconds: float,
    check_seconds: float,
) -> None:
    """Hold `session` open while there is work or wake calls; close it after `idle_seconds` without either, and
    open it again on the next wake. Returns when `stop` is set (also while the session is still opening, which
    can take long when the database is unreachable) or the worker's run ends by itself."""
    stopping = asyncio.create_task(stop.wait())

    async def awake_until_idle(opened: asyncio.Event) -> bool:
        """True to end the process, False to go quiet."""
        loop = asyncio.get_running_loop()
        async with session() as awake:
            opened.set()
            quiet_since = loop.time()
            while True:
                waking = asyncio.create_task(wake.wait())
                try:
                    await asyncio.wait(
                        {waking, stopping, awake.running}, timeout=check_seconds, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    waking.cancel()
                if stop.is_set():
                    return True
                if awake.running.done():
                    awake.running.result()
                    return True
                try:
                    busy = not wake.is_set() and await awake.has_work()
                except Exception as exc:  # noqa: BLE001 - if in doubt, stay awake
                    logger.warning("looking for outstanding work failed: %s", type(exc).__name__)
                    busy = True
                if busy or wake.is_set():  # a call may have arrived while we looked
                    wake.clear()
                    quiet_since = loop.time()
                elif loop.time() - quiet_since >= idle_seconds:
                    return False

    try:
        while not stop.is_set():
            wake.clear()
            opened = asyncio.Event()
            holding = asyncio.create_task(awake_until_idle(opened))
            try:
                await asyncio.wait({holding, stopping}, return_when=asyncio.FIRST_COMPLETED)
                if not opened.is_set() and not holding.done():
                    holding.cancel()
                    await asyncio.wait({holding})
                    if holding.cancelled():
                        return
                if await holding:
                    return
            finally:
                if not holding.done():
                    holding.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await holding
            logger.info("nothing to do: closing database connections until woken")
            # A wake that arrived while closing is still set, so this returns at once.
            waking = asyncio.create_task(wake.wait())
            try:
                await asyncio.wait({waking, stopping}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                waking.cancel()
            if not stop.is_set():
                logger.info("woken: resuming")
    finally:
        stopping.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await stopping
