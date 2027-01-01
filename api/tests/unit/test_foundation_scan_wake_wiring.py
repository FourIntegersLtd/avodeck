"""P0d wiring: the API owns a waker for its lifetime, the worker starts its sandbox with its own settings,
and a wake is a real `zPING` that leaves the scan that follows unchanged."""

from __future__ import annotations

import asyncio
import base64
import logging
import struct
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from app import main as api_main
from app.core import sandbox
from app.core.config import ConfigError, worker_sandbox_settings
from app.core.scan import ClamdScanner, RecordedScanner, ScannerWake, ScanResult, ScanUnavailable
from app.main import create_app

pytestmark = pytest.mark.anyio


async def until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not done():
            await asyncio.sleep(0.001)


def wake_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [m for m in caplog.messages if m.startswith("scanner wake:")]


class Storage(SimpleNamespace):
    async def ensure_bucket(self) -> None:
        return None

    async def aclose(self) -> None:
        return None


class Scanner:
    def __init__(self, *, fail: bool = False) -> None:
        self.pings = 0
        self.cancelled = False
        self.fail = fail

    async def ping(self) -> None:
        self.pings += 1
        if self.fail:
            raise ScanUnavailable("zz")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def test_the_api_creates_a_waker_and_cancels_its_wake_on_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    scanner = Scanner()

    async def stop() -> None:
        return None

    monkeypatch.setattr(sandbox, "stop", stop)
    monkeypatch.setattr(api_main, "scanner_from_env", lambda: scanner)
    auth = SimpleNamespace(
        settings=SimpleNamespace(
            app_origin="https://zz.invalid", app_origins=("https://zz.invalid",), cookie_domain=None
        )
    )
    app = create_app(
        database=SimpleNamespace(),  # type: ignore[arg-type]
        region="zz",
        auth=auth,  # type: ignore[arg-type]
        storage=Storage(),  # type: ignore[arg-type]
        crypto=SimpleNamespace(),  # type: ignore[arg-type]
        features="app.worker",  # a package with no features inside
    )
    async with app.router.lifespan_context(app):
        waker = app.state.scan_waker
        assert isinstance(waker, ScannerWake)
        waker.start()
        await until(lambda: scanner.pings == 1)
        assert not scanner.cancelled
    assert scanner.cancelled
    assert app.state.scan_waker is None


async def test_the_worker_starts_its_sandbox_with_the_worker_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.worker import main as worker_main

    started: list[tuple[Any, ...]] = []

    async def start(settings: Any = None, *, prewarm: Any = ()) -> None:
        started.append((settings, prewarm))

    async def stop() -> None:
        return None

    class Database:
        async def open(self) -> None:
            return None

        async def close(self) -> None:
            return None

    class Worker:
        database = Database()

        async def __aenter__(self) -> Worker:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def run(self, **kwargs: object) -> None:
            return None

    monkeypatch.setattr(sandbox, "start", start)
    monkeypatch.setattr(sandbox, "stop", stop)
    monkeypatch.setattr(worker_main, "build_worker", lambda env, features="": Worker())
    env = {
        "KEY_PROVIDER": "local",
        "LOCAL_MASTER_KEY": base64.b64encode(bytes(32)).decode(),
        "SANDBOX_POOL_SIZE": "2",
        "WORKER_SANDBOX_POOL_SIZE": "5",
        "WORKER_SANDBOX_LAZY": "1",
    }
    await worker_main.run(env, features="app.worker")
    assert started == [(worker_sandbox_settings(env), worker_main.SANDBOX_PREWARM)]
    assert (started[0][0].pool_size, started[0][0].lazy) == (5, True)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WORKER_SANDBOX_POOL_SIZE", "many"),
        ("WORKER_SANDBOX_POOL_SIZE", "0"),
        ("WORKER_SANDBOX_LAZY", "maybe"),
        ("WORKER_SANDBOX_IDLE_SECONDS", "-1"),
        ("SANDBOX_POOL_SIZE", "many"),
        ("SANDBOX_LAZY", "maybe"),
    ],
)
def test_a_bad_sandbox_value_is_reported_under_the_name_that_was_set(name: str, value: str) -> None:
    with pytest.raises(ConfigError) as error:
        worker_sandbox_settings({name: value})
    assert str(error.value).startswith(f"{name} must ")


async def test_a_failed_wake_pings_once_says_unavailable_and_the_next_upload_tries_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scanner = Scanner(fail=True)
    wake = ScannerWake(scanner)
    with caplog.at_level(logging.INFO, logger="app.core.scan"):
        wake.start()
        await until(lambda: len(wake_lines(caplog)) == 1)
        assert scanner.pings == 1
        assert wake_lines(caplog)[0].startswith("scanner wake: unavailable in ")
        wake.start()
        await until(lambda: len(wake_lines(caplog)) == 2)
        await wake.aclose()
    assert scanner.pings == 2


async def test_a_wake_still_going_at_shutdown_pings_once_and_says_cancelled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scanner = Scanner()
    wake = ScannerWake(scanner)
    with caplog.at_level(logging.INFO, logger="app.core.scan"):
        wake.start()
        await until(lambda: scanner.pings == 1)
        await wake.aclose()
    assert scanner.pings == 1
    assert len(wake_lines(caplog)) == 1
    assert wake_lines(caplog)[0].startswith("scanner wake: cancelled in ")


async def test_the_stand_in_scanner_answers_a_ping() -> None:
    await RecordedScanner().ping()


async def test_a_wake_then_a_scan_over_the_wire_sends_clamd_every_byte(caplog: pytest.LogCaptureFixture) -> None:
    commands: list[bytes] = []
    received = bytearray()

    async def clamd(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        command = await reader.readuntil(b"\0")
        commands.append(command)
        if command == b"zPING\0":
            writer.write(b"PONG\0")
        else:
            while size := struct.unpack(">I", await reader.readexactly(4))[0]:
                received.extend(await reader.readexactly(size))
            writer.write(b"stream: OK\0")
        await writer.drain()
        writer.close()

    parts = [b"a" * 70_000, b"", bytes(range(256)) * 1000, b"end"]

    async def chunks() -> AsyncIterator[bytes]:
        for part in parts:
            yield part

    async with await asyncio.start_server(clamd, "127.0.0.1", 0) as server:
        scanner = ClamdScanner("127.0.0.1", server.sockets[0].getsockname()[1], timeout_s=5)
        wake = ScannerWake(scanner)
        with caplog.at_level(logging.INFO, logger="app.core.scan"):
            wake.start()
            await until(lambda: len(wake_lines(caplog)) == 1)
            await wake.aclose()
        assert wake_lines(caplog)[0].startswith("scanner wake: ready in ")
        assert await scanner.scan(chunks()) == ScanResult(clean=True)
    assert commands == [b"zPING\0", b"zINSTREAM\0"]
    assert bytes(received) == b"".join(parts)
