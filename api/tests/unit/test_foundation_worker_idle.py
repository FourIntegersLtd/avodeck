"""Sleep when idle (Railway Serverless): with WORKER_IDLE_SECONDS set, a worker with nothing to do closes every
database connection and stays listening on PORT; a request wakes it. Unset, the worker runs as before."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator, Callable

import pytest

from app.core.config import ConfigError, worker_idle_seconds, worker_port, worker_wake_urls
from app.worker.idle import Awake

pytestmark = pytest.mark.anyio


def test_idle_sleeping_is_off_unless_the_setting_is_there() -> None:
    assert worker_idle_seconds({}) is None
    assert worker_idle_seconds({"WORKER_IDLE_SECONDS": " "}) is None
    assert worker_idle_seconds({"WORKER_IDLE_SECONDS": "300"}) == 300


def test_an_idle_window_shorter_than_two_minutes_is_refused() -> None:
    # The API skips wake calls for a minute after one; the window must be well over that.
    with pytest.raises(ConfigError, match="WORKER_IDLE_SECONDS"):
        worker_idle_seconds({"WORKER_IDLE_SECONDS": "60"})


def test_the_wake_port_comes_from_port() -> None:
    assert worker_port({}) == 8080
    assert worker_port({"PORT": "9090"}) == 9090


def test_wake_urls_are_a_comma_list_and_off_when_unset() -> None:
    assert worker_wake_urls({}) == ()
    assert worker_wake_urls({"WORKER_WAKE_URLS": " http://a.railway.internal:8080, http://b:8080 ,"}) == (
        "http://a.railway.internal:8080",
        "http://b:8080",
    )
    with pytest.raises(ConfigError, match="WORKER_WAKE_URLS"):
        worker_wake_urls({"WORKER_WAKE_URLS": "a.railway.internal:8080"})


async def _call(host: str, port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection(host, port)
    writer.write(request)
    await writer.drain()
    answer = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return answer


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
async def test_any_request_wakes_the_listener_over_ipv4_and_ipv6(host: str) -> None:
    from app.worker.idle import WakeListener

    wake = asyncio.Event()
    listener = WakeListener(0, wake)
    await listener.start()
    try:
        answer = await _call(host, listener.port_for(host), b"POST /wake HTTP/1.1\r\nHost: x\r\n\r\n")
    finally:
        await listener.stop()
    assert answer.startswith(b"HTTP/1.1 204")
    assert wake.is_set()


class Sessions:
    """A stand-in for the worker's open state: records when it opened and closed."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.busy = False
        self.broken = False
        self.on_check: Callable[[], None] = lambda: None
        self.on_close: Callable[[], None] = lambda: None
        self.run_ends = asyncio.Event()

    @contextlib.asynccontextmanager
    async def __call__(self) -> AsyncIterator[Awake]:

        self.events.append("open")
        running = asyncio.create_task(self.run_ends.wait())

        async def has_work() -> bool:
            self.on_check()
            if self.broken:
                raise OSError("database gone")
            return self.busy

        try:
            yield Awake(running=running, has_work=has_work)
        finally:
            running.cancel()
            self.on_close()
            self.events.append("close")


@contextlib.asynccontextmanager
async def sleeping(sessions: Sessions, *, idle: float = 0.1) -> AsyncIterator[tuple[asyncio.Event, asyncio.Event]]:
    from app.worker.idle import sleep_when_idle

    wake, stop = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(sleep_when_idle(sessions, wake=wake, stop=stop, idle_seconds=idle, check_seconds=0.02))
    try:
        yield wake, stop
    finally:
        stop.set()
        await asyncio.wait_for(task, 2)


async def test_an_idle_worker_closes_and_a_wake_opens_it_again() -> None:
    sessions = Sessions()
    async with sleeping(sessions) as (wake, _):
        await asyncio.sleep(0.3)
        assert sessions.events == ["open", "close"]
        await asyncio.sleep(0.2)
        assert sessions.events == ["open", "close"]  # quiet: nothing is opened or asked
        wake.set()
        await asyncio.sleep(0.04)
        assert sessions.events == ["open", "close", "open"]


async def test_outstanding_work_keeps_the_worker_awake() -> None:
    sessions = Sessions()
    sessions.busy = True
    async with sleeping(sessions):
        await asyncio.sleep(0.3)
        assert sessions.events == ["open"]


async def test_a_failed_look_at_the_queue_keeps_the_worker_awake() -> None:
    sessions = Sessions()
    sessions.broken = True
    async with sleeping(sessions):
        await asyncio.sleep(0.3)
        assert sessions.events == ["open"]


async def test_wake_calls_keep_the_worker_awake() -> None:
    sessions = Sessions()
    async with sleeping(sessions, idle=0.15) as (wake, _):
        for _ in range(8):
            wake.set()
            await asyncio.sleep(0.05)
        assert sessions.events == ["open"]


async def test_a_wake_that_arrives_while_the_worker_is_closing_is_not_lost() -> None:
    sessions = Sessions()
    async with sleeping(sessions) as (wake, _):

        def arrive() -> None:
            sessions.on_close = lambda: None
            wake.set()

        sessions.on_close = arrive
        await asyncio.sleep(0.2)
        assert sessions.events[:3] == ["open", "close", "open"]


async def test_stopping_closes_an_open_worker_and_ends_a_quiet_one() -> None:
    busy = Sessions()
    busy.busy = True
    async with sleeping(busy):
        await asyncio.sleep(0.05)
    assert busy.events == ["open", "close"]
    quiet = Sessions()
    async with sleeping(quiet):
        await asyncio.sleep(0.3)
    assert quiet.events == ["open", "close"]


async def test_a_worker_run_that_ends_by_itself_ends_the_process() -> None:
    from app.worker.idle import sleep_when_idle

    sessions = Sessions()
    sessions.run_ends.set()
    await asyncio.wait_for(
        sleep_when_idle(sessions, wake=asyncio.Event(), stop=asyncio.Event(), idle_seconds=60, check_seconds=0.02), 2
    )
    assert sessions.events == ["open", "close"]


async def test_the_worker_only_sleeps_when_the_setting_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.worker import main as worker_main

    seen: list[tuple[int, int]] = []

    async def fake_sleeping(env: object, features: str, *, idle_seconds: int, port: int) -> None:
        seen.append((idle_seconds, port))

    monkeypatch.setattr(worker_main, "run_sleeping", fake_sleeping)
    key = {"KEY_PROVIDER": "local", "LOCAL_MASTER_KEY": os.environ["LOCAL_MASTER_KEY"]}
    await worker_main.run({**key, "WORKER_IDLE_SECONDS": "300", "PORT": "9001"})
    assert seen == [(300, 9001)]


async def test_stop_while_the_worker_is_still_opening_ends_it() -> None:
    from app.worker.idle import sleep_when_idle

    events: list[str] = []

    @contextlib.asynccontextmanager
    async def never_opens() -> AsyncIterator[Awake]:
        try:
            events.append("opening")
            await asyncio.Event().wait()  # the database open retry
            yield Awake(running=asyncio.Future(), has_work=nothing)
        finally:
            events.append("cleaned up")

    async def nothing() -> bool:
        return False

    stop = asyncio.Event()
    task = asyncio.create_task(
        sleep_when_idle(never_opens, wake=asyncio.Event(), stop=stop, idle_seconds=60, check_seconds=0.02)
    )
    await asyncio.sleep(0.05)
    stop.set()
    done, _ = await asyncio.wait({task}, timeout=2)
    task.cancel()
    assert done and task.result() is None
    assert events == ["opening", "cleaned up"]


async def test_a_worker_cancelled_while_opening_closes_what_it_had_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import sandbox
    from app.worker import main as worker_main

    events: list[str] = []

    class Database:
        async def open(self) -> None:
            events.append("opening")
            await asyncio.Event().wait()

        async def close(self) -> None:
            events.append("database closed")

    class Worker:
        database = Database()

    async def started(*args: object, **kwargs: object) -> None:
        return None

    async def stopped() -> None:
        events.append("sandbox stopped")

    monkeypatch.setattr(worker_main, "build_worker", lambda env, features: Worker())
    for name in ("scanner_from_env", "check_cell_key"):
        monkeypatch.setattr(worker_main, name, lambda source: None)
    monkeypatch.setattr(worker_main, "sweep_scratch", lambda: None)
    monkeypatch.setattr(worker_main, "check_pipeline_window", lambda source, concurrency: None)
    monkeypatch.setattr(sandbox, "start", started)
    monkeypatch.setattr(sandbox, "stop", stopped)

    async def open_it() -> None:
        async with worker_main.opened({}, "app.features"):
            raise AssertionError("never opens")

    task = asyncio.create_task(open_it())
    await asyncio.sleep(0.05)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert events == ["opening", "sandbox stopped", "database closed"]
