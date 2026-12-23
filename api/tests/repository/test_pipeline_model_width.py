"""The sort step runs as many model calls at once as the provider allows, whatever the size of the worker's pool: a
call holds no connection while the model answers. Only the database work around the calls is held to the pool less
its reserve, so no task waits for a connection until it times out."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.core.config import ProviderLimits as Limits
from app.core.db import job_checkouts
from app.features.pipeline import service
from tests.repository.test_pipeline_extract import storage  # noqa: F401
from tests.repository.test_pipeline_kit_limits import (  # noqa: F401
    RESERVE,
    database_work_around_calls,
    opened_args,
    run,
)

pytestmark = pytest.mark.anyio

POOL = 6  # production's `WORKER_DB_POOL_MAX`
PAGES = 20  # one call each (the limits below allow one page to a call)


async def test_the_providers_limit_of_calls_is_in_flight_on_a_small_pool(
    opened_args: tuple[Any, ...],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    kit, _, finished = await run(opened_args, Limits(1000, 1, 8000, 12), pages=PAGES, pool=POOL)
    assert set(finished.values()) == {"done"}
    assert POOL - RESERVE < kit.peak <= 12, f"{kit.peak} calls in flight at most"
    starts = [r.getMessage() for r in caplog.get_records("call") if "step=sort event=start" in r.getMessage()]
    assert starts and "concurrency=12" in starts[0]


async def test_the_database_work_around_the_calls_stays_inside_the_pool_less_its_reserve(
    opened_args: tuple[Any, ...],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spies = database_work_around_calls(monkeypatch)
    after: list[asyncio.Semaphore | None] = []

    duplicates = service._duplicates

    async def next_step(ctx: Any, services: Any) -> None:
        after.append(job_checkouts.get())
        await duplicates(ctx, services)

    monkeypatch.setattr(service, "_duplicates", next_step)
    _, _, finished = await run(opened_args, Limits(1000, 1, 8000, 12), pages=PAGES, pool=POOL)
    assert set(finished.values()) == {"done"}
    spy = spies[0]
    assert spy.total >= 2 * PAGES, f"{spy.total} checkouts were counted against the job's limit"
    assert spy.peak <= POOL - RESERVE, f"{spy.peak} connections held at once"
    assert spy.nested == 0, "a task took a second connection while it held one"
    assert after == [None], "the limit outlived the sort step"
