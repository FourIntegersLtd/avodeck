"""Slice A, P2c: the read job sizes its calls with the batch sizer and holds them to the limiter (ninth review 6;
seventh review D). The sizer's own bounds are tested in `test_pipeline_focus_batches.py`."""

# ruff: noqa: F811  (the fixtures imported by name are asked for by name)
from __future__ import annotations

import asyncio
from typing import Any

import psycopg
import pytest

from app.core.ai.kit import AiTask
from app.core.ai.limiter import TokenLimiter
from app.features.pipeline import focus_read_job
from tests.repository.test_pipeline_focus_issue_job import freeze, owed, screened
from tests.repository.test_pipeline_focus_job import focus_on, run  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    h,
    reader,
    reads,
    storage,
)
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
job_flags = pytest.mark.usefixtures("focus_on", "ai_read_on")


async def entries(admin: psycopg.Connection, seed: Seed, h: Any, *texts: str) -> list[Any]:
    rows = Dated(admin, seed, h)
    made = [(await rows.entry(text))[0] for text in texts]
    freeze(admin, h)
    return made


@job_flags
async def test_a_call_holds_as_many_entries_as_the_sizer_allows(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_BATCH_MAX_ENTRIES", "2")
    monkeypatch.setattr(focus_read_job, "AT_ONCE", 1)
    await entries(admin, seed, h, *["zz zz"] * 5)
    await run(h)
    assert reader.asked() == [2, 2, 1]


@job_flags
async def test_a_call_closes_at_the_input_limit(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_BATCH_INPUT_TOKENS", "60")
    await entries(admin, seed, h, *[" ".join(["zzfiller"] * 5)] * 3)
    await run(h)
    assert reader.asked() == [1, 1, 1]


@job_flags
async def test_the_output_cap_is_the_setting(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_BATCH_OUTPUT_CAP_TOKENS", "16384")
    await entries(admin, seed, h, "zz zz")
    await run(h)
    assert [r.max_tokens for r in reader.requests] == [16384]


@job_flags
async def test_an_entry_too_long_to_ask_about_owes_its_page_and_is_never_cut(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_BATCH_INPUT_TOKENS", "60")
    monkeypatch.setenv("FOCUS_BATCH_ENTRY_CEILING_TOKENS", "60")
    long, short = await entries(admin, seed, h, " ".join(["zzfiller"] * 40), "zz zz")
    await run(h)
    assert reader.asked() == [1]
    assert reads(admin, h) == {long: ("not_eligible", None), short: ("read", "none")}
    assert owed(admin, h) == [("processing_exception", "too_long", None, long)]
    assert screened(admin, h) == [True]


def task(max_tokens: int = 100) -> AiTask:
    return AiTask("T-07d", "zz", "sonnet", "zz", {"type": "object"}, max_tokens=max_tokens)


class Settings:
    limiter_tpm = 10_000
    bedrock_rpm_limit = 1000
    bedrock_concurrency = 1
    output_token_weight = 1


class Kit:
    direct = None
    settings = Settings()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0)


async def test_a_cancelled_call_closes_its_reservation(monkeypatch: pytest.MonkeyPatch) -> None:
    charged: list[int] = []
    monkeypatch.setattr(TokenLimiter, "charge", lambda self, reservation, now: charged.append(reservation.tokens))

    async def call() -> None:
        async with focus_read_job._limited(Kit(), task(), 10):  # type: ignore[arg-type]
            await asyncio.sleep(60)

    running = asyncio.create_task(call())
    await asyncio.sleep(0.01)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert charged == [110]


async def test_one_queue_offers_its_head_until_it_is_admitted() -> None:
    order: list[str] = []
    gate = asyncio.Event()

    async def call(name: str, estimate: int) -> None:
        async with focus_read_job._limited(Kit(), task(), estimate):  # type: ignore[arg-type]
            order.append(name)
            await gate.wait()

    first = asyncio.create_task(call("first", 10))
    await asyncio.sleep(0.01)
    large = asyncio.create_task(call("large", 5000))
    await asyncio.sleep(0.01)
    small = asyncio.create_task(call("small", 1))
    await asyncio.sleep(0.01)
    gate.set()
    await asyncio.gather(first, large, small)
    assert order == ["first", "large", "small"]


def test_the_input_estimate_is_high() -> None:
    assert focus_read_job.high_estimate("x" * 100) >= 50
