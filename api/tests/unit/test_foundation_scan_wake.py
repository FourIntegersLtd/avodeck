"""P0d: the scanner is woken when an upload starts, in the background, and the scan itself does not change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

import pytest

from app.core.config import sandbox_settings, worker_sandbox_settings
from app.core.scan import ClamdScanner, RecordedScanner, ScannerWake, ScanUnavailable

pytestmark = pytest.mark.anyio


class FakeScanner:
    def __init__(self, *, hang: bool = False, fail: bool = False) -> None:
        self.pings = 0
        self.hang = hang
        self.fail = fail
        self.release = asyncio.Event()

    async def ping(self) -> None:
        self.pings += 1
        if self.hang:
            await asyncio.Event().wait()
        if self.fail:
            raise ScanUnavailable("clamd did not answer (OSError)")
        await self.release.wait()


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_starting_an_upload_wakes_the_scanner_once() -> None:
    scanner = FakeScanner()
    wake = ScannerWake(scanner)
    wake.start()
    await settle()
    assert scanner.pings == 1
    scanner.release.set()
    await wake.aclose()


async def test_uploads_starting_together_share_one_wake() -> None:
    scanner = FakeScanner()
    wake = ScannerWake(scanner)
    for _ in range(5):
        wake.start()
    await settle()
    assert scanner.pings == 1
    scanner.release.set()
    await wake.aclose()


async def test_a_scanner_that_never_wakes_does_not_delay_or_fail_the_upload() -> None:
    scanner = FakeScanner(hang=True)
    wake = ScannerWake(scanner)
    async with asyncio.timeout(1):
        wake.start()  # returns at once, never raises
        await wake.aclose()  # shutdown cancels the wake cleanly
    failing = ScannerWake(FakeScanner(fail=True))
    failing.start()
    await settle()
    await failing.aclose()  # a failed wake is not an error for anyone


async def test_a_wake_on_the_stand_in_scanner_does_nothing() -> None:
    wake = ScannerWake(RecordedScanner())
    wake.start()
    await wake.aclose()


async def test_a_file_is_still_scanned_in_full_after_a_wake() -> None:
    scanner = ClamdScanner("127.0.0.1", 1, wake_s=0)
    pinged = False

    async def ping() -> None:
        nonlocal pinged
        pinged = True

    scanner.ping = ping  # type: ignore[method-assign]
    wake = ScannerWake(scanner)
    wake.start()
    await settle()
    await wake.aclose()
    assert pinged

    async def chunks() -> AsyncIterator[bytes]:
        yield b"data"

    # A woken scanner is not a verdict: with nothing listening the scan still fails closed.
    with pytest.raises(ScanUnavailable):
        await scanner.scan(chunks())


async def test_the_wake_log_line_has_only_an_outcome_and_milliseconds(caplog: pytest.LogCaptureFixture) -> None:
    scanner = FakeScanner()
    scanner.release.set()
    wake = ScannerWake(scanner)
    with caplog.at_level(logging.INFO, logger="app.core.scan"):
        wake.start()
        await settle()
        await wake.aclose()
    lines = [r for r in caplog.records if r.name == "app.core.scan" and "wake" in r.getMessage()]
    assert len(lines) == 1
    assert lines[0].args is not None and len(lines[0].args) == 2
    label, millis = lines[0].args  # type: ignore[misc]
    assert label == "ready" and isinstance(millis, int) and millis >= 0
    assert lines[0].getMessage() == f"scanner wake: ready in {millis} ms"


def test_worker_sandbox_settings_override_the_shared_ones_for_the_worker_only() -> None:
    env = {
        "SANDBOX_POOL_SIZE": "2",
        "SANDBOX_LAZY": "1",
        "SANDBOX_IDLE_SECONDS": "30",
        "WORKER_SANDBOX_POOL_SIZE": "4",
        "WORKER_SANDBOX_LAZY": "0",
        "WORKER_SANDBOX_IDLE_SECONDS": "0",
    }
    api, worker = sandbox_settings(env), worker_sandbox_settings(env)
    assert (api.pool_size, api.lazy, api.idle_seconds) == (2, True, 30.0)
    assert (worker.pool_size, worker.lazy, worker.idle_seconds) == (4, False, 0.0)


def test_with_no_worker_settings_both_processes_keep_todays_values() -> None:
    for env in ({}, {"SANDBOX_POOL_SIZE": "3", "SANDBOX_LAZY": "1", "SANDBOX_IDLE_SECONDS": "9"}):
        assert worker_sandbox_settings(env) == sandbox_settings(env)
