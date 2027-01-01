"""Stage timings: usage outside a sort batch, a child stage's log lines, and a write that holds nothing up."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from app.features.pipeline import stage_timings, steplog

pytestmark = pytest.mark.anyio
JOB, CASE = uuid.uuid4(), uuid.uuid4()


class Ctx:
    """The step's own count is the first transaction; the timing's write is any later one."""

    job_id, case_id, attempt = JOB, CASE, 1

    def __init__(self, write_takes: float = 0.0) -> None:
        self.write_takes = write_takes
        self.written: list[tuple[Any, ...]] = []
        self.opened = 0
        self.writing = asyncio.Event()

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        self.opened += 1

        async def execute(_sql: str, params: tuple[Any, ...]) -> None:
            self.writing.set()
            await asyncio.sleep(self.write_takes)
            self.written.append(params)

        yield SimpleNamespace(execute=execute)


async def _pending(conn: Any, case: uuid.UUID) -> tuple[str, int, int]:
    return "pages", 1, 0


def _called(kit: Any) -> None:
    for hook in kit.usage_hooks:
        hook(SimpleNamespace(input_tokens=100, output_tokens=30, ok=True))


async def test_a_model_call_outside_a_sort_batch_counts_into_its_stage() -> None:
    kit = SimpleNamespace(usage_hooks=[])
    steplog.tap_usage(kit)  # type: ignore[arg-type]
    async with steplog.logged_step(Ctx(), "missing", _pending, 4) as run:  # type: ignore[arg-type]
        _called(kit)
        _called(kit)
    assert (run.model_calls, run.input_tokens, run.output_tokens) == (2, 200, 60)


async def test_a_batch_that_fails_still_counts_its_calls_and_a_logged_one_counts_once() -> None:
    kit = SimpleNamespace(usage_hooks=[])
    steplog.tap_usage(kit)  # type: ignore[arg-type]
    async with steplog.logged_step(Ctx(), "sort", _pending, 4) as run:  # type: ignore[arg-type]
        with steplog.batch_usage([1, 2]) as usage:
            _called(kit)
            usage.log(JOB, CASE)
        with contextlib.suppress(ValueError), steplog.batch_usage([3]):
            _called(kit)
            raise ValueError
    assert (run.model_calls, run.input_tokens, run.output_tokens) == (2, 200, 60)


async def test_a_page_batch_child_stage_writes_its_row_and_no_log_line(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ctx = Ctx()
    async with steplog.timed_step(ctx, "ocr") as run:  # type: ignore[arg-type]
        run.page_failed(3, ValueError("x"), ms=5.0)
    assert len(ctx.written) == 1
    assert [r for r in caplog.records if r.name.startswith("app.")] == []


async def test_a_slow_write_is_given_up_within_a_second() -> None:
    assert stage_timings.WRITE_SECONDS <= 1.0


async def test_a_cancelled_stage_does_not_wait_for_its_timing() -> None:
    ctx, inside = Ctx(write_takes=0.3), asyncio.Event()

    async def stage() -> None:
        async with steplog.logged_step(ctx, "ocr", _pending, 4):  # type: ignore[arg-type]
            inside.set()
            await asyncio.sleep(60)

    task = asyncio.create_task(stage())
    await inside.wait()
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=0.1)
    assert task in done and task.cancelled()
    await asyncio.sleep(0.4)
    assert len(ctx.written) == 1  # the row is still written, after the job has moved on


async def test_a_cancellation_during_the_write_is_not_delayed() -> None:
    ctx = Ctx(write_takes=0.3)

    async def stage() -> None:
        async with steplog.logged_step(ctx, "ocr", _pending, 4):  # type: ignore[arg-type]
            pass

    task = asyncio.create_task(stage())
    await ctx.writing.wait()
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=0.1)
    assert task in done and task.cancelled()
    await asyncio.sleep(0.4)
    assert len(ctx.written) == 1
