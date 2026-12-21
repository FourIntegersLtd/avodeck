"""Hand a test's parser children to the next test instead of ending them.

A parser child takes about a second of processor time to start (it imports the parsing modules), and each test has an
event loop of its own, so a pool per test spent most of the pipeline tests' time starting children. In the worker one
child serves up to `recycle_after` tasks; `kept_children()` does the same across tests in one process. Only children
that are alive, idle and started with the same settings are handed on; any other is ended by `sandbox.stop()`.
They end with their file (tests/conftest.py). A test that times a cold start calls `end_kept_children()` first.
"""

from __future__ import annotations

import contextlib
import subprocess
import threading
from collections.abc import AsyncIterator, Callable
from unittest import mock

from app.core import sandbox

MAX_KEPT = 4  # the largest default pool

type _Settings = tuple[int, tuple[str, ...]]

_kept: list[tuple[_Settings, sandbox._Child]] = []
_lock = threading.Lock()  # children start in threads
_start_new = sandbox._start_child


def _start_or_reuse(
    memory_bytes: int, prewarm: tuple[str, ...], seen: Callable[[subprocess.Popen[bytes]], None]
) -> sandbox._Child:
    while True:
        with _lock:
            at = next((i for i, (made_with, _) in enumerate(_kept) if made_with == (memory_bytes, prewarm)), None)
            child = _kept.pop(at)[1] if at is not None else None
        if child is None:
            return _start_new(memory_bytes, prewarm, seen)
        if child.alive():
            seen(child.process)
            return child
        child.kill()


def _keep_idle_children() -> None:
    """Take every healthy child nobody is using out of the pool, before the pool is stopped."""
    pool = sandbox._pool
    if pool is None:
        return
    for mine in pool.loops.values():
        idle = [mine.idle.get_nowait() for _ in range(mine.idle.qsize())]  # a slot in this queue is held by no call
        for slot in idle:
            with slot.lock, _lock:
                child = slot.child
                healthy = child is not None and child.alive() and child.tasks < slot.cfg.recycle_after
                if child is not None and healthy and len(_kept) < MAX_KEPT:
                    _kept.append(((slot.cfg.memory_bytes, slot.prewarm), child))
                    slot.child = None
            mine.idle.put_nowait(slot)  # a call still waiting for a slot gets one, and `stop()` then refuses it


def end_kept_children() -> None:
    """For a test that measures or needs a fresh start: the next pool starts children of its own."""
    with _lock:
        ending = [child for _, child in _kept]
        _kept.clear()
    for child in ending:
        child.kill()


@contextlib.asynccontextmanager
async def kept_children() -> AsyncIterator[None]:
    """The parser pool of one test: starts from the children the last test left, and leaves its own to the next."""
    with mock.patch.object(sandbox, "_start_child", _start_or_reuse):
        try:
            yield
        finally:
            _keep_idle_children()
            await sandbox.stop()
