"""Demo mode: parser children start only when a call needs one (`SANDBOX_LAZY`) and end after a quiet spell
(`SANDBOX_IDLE_SECONDS`), so an idle service holds no parser processes. Off by default."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any

import pytest

from app.core import sandbox
from app.core.config import ConfigError, SandboxSettings, sandbox_settings
from app.core.sandbox import run
from tests.support import sandbox_fns as fns

pytestmark = pytest.mark.anyio

PREWARM = ("json",)


def settings(**kw: Any) -> SandboxSettings:
    base: dict[str, Any] = {"pool_size": 1, "timeout_seconds": 20.0, "memory_bytes": 512 * 1024 * 1024}
    return SandboxSettings(**{**base, **kw})


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


async def until(check: Callable[[], bool], seconds: float = 10.0) -> bool:
    for _ in range(int(seconds / 0.05)):
        if check():
            return True
        await asyncio.sleep(0.05)
    return check()


def test_demo_mode_is_off_unless_set() -> None:
    cfg = sandbox_settings({})
    assert cfg.lazy is False and cfg.idle_seconds == 0


def test_demo_mode_reads_its_settings() -> None:
    cfg = sandbox_settings({"SANDBOX_LAZY": "1", "SANDBOX_IDLE_SECONDS": "600"})
    assert cfg.lazy is True and cfg.idle_seconds == 600


def test_a_misspelt_lazy_setting_stops_the_process() -> None:
    with pytest.raises(ConfigError):
        sandbox_settings({"SANDBOX_LAZY": "maybe"})


async def test_lazy_start_with_prewarm_starts_no_child_until_the_first_call() -> None:
    await sandbox.start(settings(pool_size=2, lazy=True), prewarm=PREWARM)
    try:
        await asyncio.sleep(0.5)
        assert not sandbox._live
        assert await run(fns.add, 2, 3) == 5
        assert len(sandbox._live) == 1  # only the slot that took the call started a child
    finally:
        await sandbox.stop()


async def test_eager_start_with_prewarm_still_starts_children_at_once() -> None:
    await sandbox.start(settings(pool_size=2), prewarm=PREWARM)
    try:
        assert await until(lambda: len(sandbox._live) == 2)
    finally:
        await sandbox.stop()


async def test_children_end_after_the_idle_window_and_come_back_on_the_next_call() -> None:
    await sandbox.start(settings(idle_seconds=0.3))
    try:
        first = await run(fns.pid)
        assert await until(lambda: not sandbox._live and gone(first))
        second = await run(fns.pid)
        assert second != first
        assert await run(fns.add, 1, 1) == 2
    finally:
        await sandbox.stop()


async def test_children_started_at_boot_end_after_the_idle_window_with_no_call() -> None:
    await sandbox.start(settings(pool_size=2, idle_seconds=2.0), prewarm=PREWARM)
    try:
        assert await until(lambda: len(sandbox._live) == 2)
        assert await until(lambda: not sandbox._live)
    finally:
        await sandbox.stop()


async def test_a_call_longer_than_the_idle_window_is_not_ended() -> None:
    await sandbox.start(settings(idle_seconds=0.2))
    try:
        first = await run(fns.sleep_for, 1.0)  # three idle windows long: the child must answer, not be reaped
        assert await run(fns.pid) == first
    finally:
        await sandbox.stop()


async def test_no_idle_window_keeps_children_running() -> None:
    await sandbox.start(settings())
    try:
        first = await run(fns.pid)
        await asyncio.sleep(0.6)
        assert await run(fns.pid) == first
    finally:
        await sandbox.stop()
