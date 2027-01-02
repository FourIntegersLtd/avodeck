"""The API wakes sleeping workers (WORKER_WAKE_URLS): at start-up and after state-changing requests, at most about
once a minute, without ever delaying or failing a request. The cron run wakes them too."""

from __future__ import annotations

import asyncio
import logging
from typing import cast

import httpx
import pytest
from fastapi import FastAPI, Response

from app.core.wake import WakeWorkersMiddleware, WorkerWaker

pytestmark = pytest.mark.anyio

URLS = ("http://worker.invalid:8080", "http://worker-interactive.invalid:8080")


class Calls:
    def __init__(self, fail: int = 0) -> None:
        self.urls: list[str] = []
        self.fail = fail
        self.now = 1000.0
        self.waits: list[float] = []

    async def send(self, url: str) -> None:
        self.urls.append(url)
        if self.fail:
            self.fail -= 1
            raise httpx.ConnectError("asleep")

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)

    def waker(self, urls: tuple[str, ...] = URLS) -> WorkerWaker:
        return WorkerWaker(urls, send=self.send, clock=lambda: self.now, sleep=self.sleep)


async def test_a_poke_calls_every_worker_once_a_minute() -> None:
    calls = Calls()
    waker = calls.waker()
    waker.poke()
    await waker.drain()
    assert sorted(calls.urls) == sorted(URLS)
    calls.now += 30
    waker.poke()
    await waker.drain()
    assert len(calls.urls) == 2
    calls.now += 31
    waker.poke()
    await waker.drain()
    assert len(calls.urls) == 4


async def test_without_urls_nothing_is_called() -> None:
    calls = Calls()
    waker = calls.waker(())
    waker.poke()
    await waker.drain()
    assert calls.urls == []


async def test_a_sleeping_worker_is_tried_again() -> None:
    calls = Calls(fail=2)
    waker = calls.waker(URLS[:1])
    waker.poke()
    await waker.drain()
    assert len(calls.urls) == 3
    assert len(calls.waits) == 2


async def test_giving_up_logs_the_type_only_and_the_next_change_tries_again(caplog: pytest.LogCaptureFixture) -> None:
    calls = Calls(fail=1000)
    waker = calls.waker(URLS[:1])
    with caplog.at_level(logging.WARNING):
        waker.poke()
        await waker.drain()
    tried = len(calls.urls)
    assert 3 <= tried <= 10
    assert "ConnectError" in caplog.text and "asleep" not in caplog.text
    waker.poke()
    await waker.drain()
    assert len(calls.urls) > tried


async def test_a_poke_never_waits_for_the_worker() -> None:
    release = asyncio.Event()

    answered: list[str] = []

    async def slow(url: str) -> None:
        await release.wait()
        answered.append(url)

    waker = WorkerWaker(URLS, send=slow)
    waker.poke()  # not a coroutine: the request goes on
    await asyncio.sleep(0)
    assert answered == []
    release.set()
    await waker.drain()
    assert sorted(answered) == sorted(URLS)
    await waker.aclose()


class Recorder:
    def __init__(self) -> None:
        self.pokes = 0

    def poke(self) -> None:
        self.pokes += 1


def _app(waker: Recorder) -> FastAPI:
    app = FastAPI()

    @app.api_route("/x", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def x() -> dict[str, bool]:
        assert waker.pokes == 0, "the workers are woken after the work is committed, not before"
        return {"ok": True}

    app.add_middleware(WakeWorkersMiddleware, waker=cast(WorkerWaker, waker))
    return app


@pytest.mark.parametrize(
    ("method", "pokes"), [("GET", 0), ("OPTIONS", 0), ("POST", 1), ("PUT", 1), ("PATCH", 1), ("DELETE", 1)]
)
async def test_only_state_changing_requests_wake(method: str, pokes: int) -> None:
    waker = Recorder()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(waker)), base_url="http://t") as client:
        await client.request(method, "/x")
    assert waker.pokes == pokes


@pytest.mark.parametrize(("status", "pokes"), [(202, 1), (303, 1), (400, 0), (403, 0), (409, 0), (429, 0), (503, 1)])
async def test_a_refused_request_wakes_nothing(status: int, pokes: int) -> None:
    waker = Recorder()
    app = FastAPI()

    @app.post("/x")
    async def x() -> Response:
        return Response(status_code=status)

    app.add_middleware(WakeWorkersMiddleware, waker=cast(WorkerWaker, waker))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        await client.post("/x")
    assert waker.pokes == pokes


async def test_a_request_that_crashes_still_wakes() -> None:
    waker = Recorder()
    app = FastAPI()

    @app.post("/x")
    async def x() -> None:
        raise RuntimeError("boom")

    app.add_middleware(WakeWorkersMiddleware, waker=cast(WorkerWaker, waker))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        await client.post("/x")
    assert waker.pokes == 1


async def test_the_api_wakes_workers_at_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import wake
    from app.main import create_app

    urls: list[str] = []

    async def send(url: str) -> None:
        urls.append(url)

    monkeypatch.setattr(wake, "post_wake", send)
    monkeypatch.setenv("WORKER_WAKE_URLS", URLS[0])
    monkeypatch.delenv("DATABASE_URL_LISTEN", raising=False)
    app = create_app(database=object(), region="zz", auth=_NoAuth(), storage=_Storage(), features="app.core")  # type: ignore[arg-type]
    async with app.router.lifespan_context(app):
        await app.state.worker_waker.drain()
    assert urls == [URLS[0]]
    assert WakeWorkersMiddleware in [cast(object, m.cls) for m in app.user_middleware]


class _NoAuth:
    class settings:  # noqa: N801
        app_origins: tuple[str, ...] = ()


class _Storage:
    async def ensure_bucket(self) -> None:
        return None


async def test_the_daily_cron_run_wakes_the_workers_after_its_work(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.worker import schedules

    events: list[str] = []

    class Database:
        async def open(self) -> None:
            events.append("open")

        async def close(self) -> None:
            events.append("close")

    class Registry:
        schedules: dict[str, object] = {}

    class Worker:
        database = Database()
        registry = Registry()

        async def __aenter__(self) -> Worker:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    async def send(url: str) -> None:
        events.append(url)

    async def no_hooks(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(schedules, "build_worker", lambda env, features: Worker())
    monkeypatch.setattr(schedules, "start_features", no_hooks)
    monkeypatch.setattr("app.core.wake.post_wake", send)
    assert await schedules.run({"WORKER_WAKE_URLS": URLS[0]}) == 0
    assert events == ["open", "close", URLS[0]]
