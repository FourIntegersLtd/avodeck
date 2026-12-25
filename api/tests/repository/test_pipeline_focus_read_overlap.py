"""Slice A: an entry is asked about in at most two sorts of a version, whatever happens to the jobs that ask (T-07d,
decision 0048).

- A page decision while the AI read runs queues a second read beside it: the two share the entries that are left, never
  ask about the same entry at the same time, and never go past the two tries together.
- A try is counted before the model is called, so an answer that was paid for counts also when its cost could not be
  written, when the connection went on the second question, when the worker died before the answer was stored, and
  when the service was busy or timed out. It is given back only when nothing can have been sent.
The model is a stand-in that answers from made-up words; no model is ever called.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable
from typing import Any

import psycopg
import pytest

from app.core.ai import pii
from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelResponse, ModelUnavailable, ServiceBusy
from app.core.ai.kit import AiKit
from app.features.pipeline import focus_read, focus_read_job, focus_read_repo
from tests.repository.test_pipeline_focus_job import (
    focus_on,  # noqa: F401  (fixture)
    run,
)
from tests.repository.test_pipeline_focus_read_job import (
    Dated,
    Reader,
    ai_read_on,  # noqa: F401  (fixture)
    dies_after,
    freeze,
    h,  # noqa: F401  (fixture)
    jobs_of,
    reads,
    recorded,
    storage,  # noqa: F401  (fixture)
)
from tests.support.focus_job import run_numbers
from tests.support.jobs import open_worker
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]
NAMED = re.compile(r"\bzzentry[a-z]\b")
CALLS_IN_A_TRY = 2  # the kit asks once more about an answer outside the schema


class Held(Reader):
    """Keeps every call waiting while `gate` is shut, and notes which entries are being asked about."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.gate.set()
        self.waiting: list[set[str]] = []
        self.asked_together: set[str] = set()
        self.calls: Counter[str] = Counter()

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        named = set(NAMED.findall(request.text))
        self.asked_together |= {name for other in self.waiting for name in other & named}
        self.calls.update(named)
        self.waiting.append(named)
        try:
            await self.gate.wait()
            return await super().invoke(request)
        finally:
            self.waiting.remove(named)


@pytest.fixture
def reader() -> Held:
    return Held()


@contextlib.asynccontextmanager
async def two_at_a_time(h: Any) -> AsyncIterator[None]:  # noqa: F811
    async with open_worker(h.registry, h.worker_db, h.worker_dsn) as worker:
        task = asyncio.create_task(worker.run(concurrency=2))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def until(ready: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + 30
    while not ready():
        assert time.monotonic() < deadline, what
        await asyncio.sleep(0.02)


async def named_entries(rows: Dated, letters: str) -> dict[str, uuid.UUID]:
    return {f"zzentry{x}": (await rows.entry(f"zz zzentry{x}"))[0] for x in letters}


async def overlap(h: Any, admin: psycopg.Connection, reader: Held, between: Any = None) -> None:  # noqa: F811
    """A sort's read is held in its first call; a second sort, as after a decision about a page, queues another read;
    both go on once each has asked."""
    before = len(jobs_of(admin, h))
    reader.gate.clear()
    async with two_at_a_time(h):
        await h.enqueue("score_focus")
        await until(lambda: len(reader.waiting) == 1, "the first read did not ask")
        if between is not None:
            await between()
        await h.enqueue("score_focus")
        await until(lambda: len(reader.waiting) == 2, "the second read did not ask")
        assert jobs_of(admin, h)[before:] == ["running", "running"]
        reader.gate.set()
        await until(lambda: jobs_of(admin, h)[before:] == ["done", "done"], "the reads did not end")


@pytest.mark.parametrize("tries_before", [0, 1])
async def test_two_reads_at_once_never_ask_the_same_entry_together_nor_past_two_tries(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
    tries_before: int,
) -> None:
    monkeypatch.setattr(focus_read, "MAX_ENTRIES", 2)
    monkeypatch.setattr(focus_read_job, "AT_ONCE", 1)
    entries = await named_entries(Dated(admin, seed, h), "abcd")
    freeze(admin, h)
    reader.script = [recorded("unknown_reason")] * 100
    for _ in range(tries_before):
        await run(h)
    await overlap(h, admin, reader)
    assert reader.asked_together == set()
    assert max(reader.calls.values()) <= focus_read_repo.MOST_SORTS * CALLS_IN_A_TRY
    for _ in range(3):
        await run(h)
    assert reader.calls == dict.fromkeys(entries, focus_read_repo.MOST_SORTS * CALLS_IN_A_TRY), "both tries were used"
    assert reads(admin, h) == dict.fromkeys(entries.values(), ("not_read", None))
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 4)


async def test_an_entry_that_became_due_while_a_read_ran_is_asked_about(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
) -> None:
    rows = Dated(admin, seed, h)
    entries = await named_entries(rows, "ab")
    freeze(admin, h)

    async def one_more() -> None:
        entries.update(await named_entries(rows, "c"))

    await overlap(h, admin, reader, one_more)
    assert reads(admin, h) == dict.fromkeys(entries.values(), ("read", "none"))
    assert reader.calls == dict.fromkeys(entries, 1), "each entry was paid for once"
    assert (await run_numbers(h))["ai_read"] == ("ran", 3, 0, 0)


async def test_an_answer_whose_cost_could_not_be_written_is_a_try(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)

    async def lost(*args: Any, **kwargs: Any) -> None:
        raise psycopg.OperationalError("zz")

    monkeypatch.setattr(AiKit, "_log", lost)
    for _ in range(4):
        await run(h)
    assert reader.calls == {"zzentrya": 2}
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 1)


@pytest.mark.parametrize("then", [ModelUnavailable("zz"), ConnectionError("zz")], ids=["paused", "connection"])
async def test_an_invalid_answer_is_a_try_when_the_second_question_finds_no_model(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    then: Exception,
) -> None:
    await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)
    calls = []
    for _ in range(4):
        reader.script = [recorded("unknown_reason"), *[then] * 20]
        before = len(reader.requests)
        await run(h)
        calls.append(len(reader.requests) - before)
    assert calls[0] == calls[1] > 1, "control: the first two sorts asked"
    assert calls[2:] == [0, 0], "the entry was paid for again"


async def test_a_worker_that_dies_before_it_stores_an_answer_has_used_a_try(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await named_entries(Dated(admin, seed, h), "ab")
    freeze(admin, h)
    with monkeypatch.context() as dying:
        dies_after(dying, 0)
        await h.enqueue("score_focus")
        await h.drain()
    assert jobs_of(admin, h) == ["failed"]
    assert reader.asked() == [2, 2], "three attempts of the job, two tries"
    await h.enqueue("score_focus")
    await h.drain()
    assert reader.asked() == [2, 2], "the next sort does not pay for a third"
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 2)


@pytest.mark.parametrize("failure", [ServiceBusy(), ModelRequestRefused("malformed_reply")], ids=["busy", "refused"])
async def test_a_call_that_may_have_been_paid_for_is_a_try_though_no_answer_came(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    """A read timeout and a dropped connection reach the pipeline as a busy service."""
    monkeypatch.setattr("app.core.ai.kit.backoff_delays", lambda *_: [])  # the kit asks once, and does not wait
    entries = await named_entries(Dated(admin, seed, h), "ab")
    freeze(admin, h)
    calls = []
    for _ in range(4):
        reader.script = [failure] * 50
        before = len(reader.requests)
        await run(h)
        calls.append(len(reader.requests) - before)
    assert calls[0] == calls[1] > 0, "control: the first two sorts asked"
    assert calls[2:] == [0, 0], "the batch was sent again"
    assert reads(admin, h) == dict.fromkeys(entries.values(), ("not_read", None))
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 2)


async def test_text_that_could_not_be_stripped_was_never_sent_and_uses_up_no_try(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("zz")

    with monkeypatch.context() as breaking:
        breaking.setattr(pii, "strip", broken)
        for _ in range(3):
            await run(h)
    assert reader.requests == []
    await run(h)
    assert reader.calls == {"zzentrya": 1}
    assert (await run_numbers(h))["ai_read"] == ("ran", 1, 0, 0)
