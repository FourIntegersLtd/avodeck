"""An error from one item starts nothing new, lets the items already running finish (their model calls are paid
for), and is raised after them. Cancellation and a closed batch run still cancel the rest at once."""

from __future__ import annotations

import asyncio

import pytest

from app.features.pipeline import service
from app.features.pipeline.batches import BatchRunClosed

pytestmark = pytest.mark.anyio

ITEMS = list(range(8))
AT_ONCE = 4


async def run_with_one_failing(error: BaseException) -> tuple[BaseException, list[int], list[int]]:
    """Items 0-3 start together; item 0 raises `error` once all four are running, item 1 raises its own error
    after that, and items 2 and 3 finish after that. Returns what `bounded` raised, what started and what
    finished."""
    started: list[int] = []
    finished: list[int] = []
    all_running = asyncio.Event()
    failed = asyncio.Event()

    async def work(item: int) -> None:
        started.append(item)
        if len(started) == AT_ONCE:
            all_running.set()
        await all_running.wait()
        if item == 0:
            failed.set()
            raise error
        await failed.wait()
        for _ in range(10):  # whatever `bounded` does about the error lands here
            await asyncio.sleep(0)
        if item == 1:
            raise RuntimeError("a later error")
        finished.append(item)

    with pytest.raises(BaseException) as raised:  # noqa: PT011 - the cases raise unrelated types
        await service.bounded(ITEMS, work, AT_ONCE)
    return raised.value, started, finished


async def test_an_error_lets_running_items_finish_starts_no_more_and_is_the_one_raised() -> None:
    first = ValueError("the first error")
    raised, started, finished = await run_with_one_failing(first)
    assert raised is first
    assert started == [0, 1, 2, 3]
    assert finished == [2, 3]


@pytest.mark.parametrize("error", [BatchRunClosed(), asyncio.CancelledError()])
async def test_a_closed_run_or_a_cancellation_cancels_the_rest_at_once(error: BaseException) -> None:
    raised, _, finished = await run_with_one_failing(error)
    assert isinstance(raised, type(error))
    assert finished == []


async def test_cancelling_the_job_cancels_the_running_items() -> None:
    running = asyncio.Event()
    cancelled: list[int] = []

    async def work(item: int) -> None:
        running.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(item)
            raise

    job = asyncio.create_task(service.bounded([1, 2], work, 2))
    await running.wait()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert sorted(cancelled) == [1, 2]
