"""Waking sleeping workers (Railway Serverless, docs/runbooks/railway.md "Sleep when idle").

A worker with `WORKER_IDLE_SECONDS` stops all database traffic when it has nothing to do, so Railway can put it to
sleep. The API (and the daily cron run) calls each URL in `WORKER_WAKE_URLS` when work may have arrived. The call
is empty: no job, id or patient text goes with it, and the worker finds its work in the database as it always has.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

import httpx
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

THROTTLE_SECONDS = 60.0  # under config.MIN_WORKER_IDLE_S: a worker woken in this window cannot have gone quiet
RETRY_DELAYS_S = (1.0, 2.0, 4.0, 8.0, 15.0, 15.0)  # a sleeping service takes a few seconds to answer
CALL_TIMEOUT_S = 10.0
STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


async def post_wake(url: str) -> None:
    """One wake call; raises unless the worker (not a proxy in front of a sleeping one) answered."""
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S, trust_env=False) as client:
        response = await client.post(url)
    if response.status_code >= 500:
        response.raise_for_status()


class WorkerWaker:
    def __init__(
        self,
        urls: tuple[str, ...],
        *,
        send: Callable[[str], Awaitable[None]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.urls = urls
        self._send = send
        self._clock = clock
        self._sleep = sleep
        self._last = float("-inf")
        self._tasks: set[asyncio.Task[None]] = set()

    def poke(self) -> None:
        """Wake every worker in the background, unless that was done within the last minute. Never waits."""
        if not self.urls or self._clock() - self._last < THROTTLE_SECONDS:
            return
        self._last = self._clock()
        for url in self.urls:
            task = asyncio.create_task(self._wake(url))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def wake_all(self) -> None:
        """Wake every worker and wait for it (a process that is about to exit)."""
        self.poke()
        await self.drain()

    async def _wake(self, url: str) -> None:
        for attempt in range(len(RETRY_DELAYS_S) + 1):
            try:
                await (self._send or post_wake)(url)
                return
            except Exception as exc:  # noqa: BLE001 - waking must never break anything; the type is enough
                if attempt == len(RETRY_DELAYS_S):
                    logger.warning("waking a worker failed after %d tries: %s", attempt + 1, type(exc).__name__)
                    self._last = float("-inf")  # the next change tries again at once
                    return
                await self._sleep(RETRY_DELAYS_S[attempt])

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def aclose(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.drain()


class WakeWorkersMiddleware:
    """After any state-changing request, once it has been answered and its transaction committed, wake the workers.
    It sits under no router, so sign-in, webhooks and link routes are covered too."""

    def __init__(self, app: ASGIApp, *, waker: WorkerWaker) -> None:
        self.app = app
        self.waker = waker

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in STATE_CHANGING:
            await self.app(scope, receive, send)
            return
        status = 0

        async def noting(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, noting)
        finally:
            # A refused request (4xx) is rolled back, so it queued nothing; a crash (no status) may have.
            if not 400 <= status < 500:
                self.waker.poke()
