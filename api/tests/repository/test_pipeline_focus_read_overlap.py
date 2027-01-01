"""Slice A: an entry is asked about in at most two sorts of a version, whatever happens to the jobs that ask (T-07d,
decision 0048).

- A page decision while the AI read runs queues a second read beside it: the two share the entries that are left, never
  ask about the same entry at the same time, and never go past the two tries together.
- When a sort ran beside a read, and that read ends without an answer for an entry that has a try left, one more read
  follows without waiting for a later sort.
- A run of a job that comes back late, after another run of it took over, changes nothing of what that one asked.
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
from app.features.pipeline import focus_read, focus_read_job, focus_read_repo, focus_repo, page_versions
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
    set_flag,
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
async def two_at_a_time(h: Any, **options: Any) -> AsyncIterator[None]:  # noqa: F811
    async with open_worker(h.registry, h.worker_db, h.worker_dsn, **options) as worker:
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


async def sorted_beside(h: Any, admin: psycopg.Connection, reader: Held) -> None:  # noqa: F811
    """A read is held in its call while a second sort runs from start to end, and finds nothing free to ask about."""
    reader.gate.clear()
    await h.enqueue("score_focus")
    await until(lambda: len(reader.waiting) == 1, "the read did not ask")
    await h.enqueue("score_focus")
    done = "select count(*) from app.jobs where case_id = %s and kind = 'score_focus' and status = 'done'"
    await until(lambda: admin.execute(done, (h.case_id,)).fetchone() == (2,), "the second sort did not end")
    assert jobs_of(admin, h) == ["running"], "control: the second sort queued no read"


async def test_a_sort_that_left_an_entry_to_a_read_without_an_answer_gets_one_more_read(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
) -> None:
    entries = await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)
    reader.script = [recorded("unknown_reason")] * 2
    async with two_at_a_time(h):
        await sorted_beside(h, admin, reader)
        reader.gate.set()
        await until(lambda: jobs_of(admin, h) == ["done", "done"], "no second read followed")
    assert reads(admin, h) == {entries["zzentrya"]: ("read", "none")}
    assert (await run_numbers(h))["ai_read"] == ("ran", 1, 0, 0)


async def test_one_more_read_follows_only_once_while_the_model_is_not_there(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
) -> None:
    await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)
    reader.script = [ModelUnavailable("zz")] * 50
    async with two_at_a_time(h):
        await sorted_beside(h, admin, reader)
        reader.gate.set()
        await until(lambda: jobs_of(admin, h) == ["done", "done"], "no second read followed")
        await asyncio.sleep(0.5)
    assert jobs_of(admin, h) == ["done", "done"], "each try is given back, so nothing else would end this"


async def test_one_more_read_follows_a_read_that_failed_for_good_beside_a_sort(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)
    keep, stored = focus_read_repo.store_batch, 0

    async def dies_first(*args: Any, **kwargs: Any) -> None:
        nonlocal stored
        stored += 1
        if stored == 1:
            raise ConnectionError("zz")
        await keep(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "store_batch", dies_first)
    async with two_at_a_time(h, max_attempts=1):
        await sorted_beside(h, admin, reader)
        reader.gate.set()
        await until(lambda: jobs_of(admin, h) == ["failed", "done"], "no second read followed")
    assert reads(admin, h) == {entries["zzentrya"]: ("read", "none")}
    assert reader.calls == {"zzentrya": 2}


async def test_a_run_that_comes_back_late_changes_nothing_of_the_run_that_took_over(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
) -> None:
    """A stalled run and the one that replaces it have the same job id."""
    entry = (await named_entries(Dated(admin, seed, h), "a"))["zzentrya"]
    version, job = freeze(admin, h), uuid.uuid4()
    set_flag(admin, False)  # sort only
    await run(h)
    admin.execute("insert into app.jobs (id, case_id, kind) values (%s, %s, 'read_focus_entries')", (job, h.case_id))
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    async with h.worker_db.job(h.case_id) as conn:
        rows = await focus_repo.entries_to_score(conn, h.case_id)

    def row() -> Any:
        found = admin.execute(
            "select status, times_asked, batch_id from app.focus_ai_reads where entry_id = %s", (entry,)
        )
        return found.fetchone()

    async def claim() -> Any:
        async with h.worker_db.job(h.case_id) as conn:
            return await focus_read_repo.claim(conn, h.case_id, version, rows, prompt_version="zz", job_id=job)

    async def store(batch_id: uuid.UUID, found: dict[uuid.UUID, focus_read.Read], unused: set[uuid.UUID]) -> None:
        async with h.worker_db.job(h.case_id) as conn:
            await focus_read_repo.store_batch(
                conn,
                h.case_id,
                version,
                rows,
                found,
                dict.fromkeys(found, "zz"),
                batch_id=batch_id,
                unused=unused,
                prompt_version="zz",
                job_id=job,
            )

    first, second = await claim(), await claim()
    assert first.entry_ids == second.entry_ids == {entry} and first.batch_id != second.batch_id
    await store(first.batch_id, {}, {entry})
    assert row() == ("asking", 2, second.batch_id), "the late run gave back or ended a try that is not its own"
    await store(second.batch_id, {entry: focus_read.Read(entry, "none", None, ())}, set())
    assert row() == ("read", 2, second.batch_id)


async def test_an_entry_whose_words_change_while_it_is_asked_about_is_asked_about_again(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    reader: Held,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ninth review 5: the answer about the old words is not used, and a read of the new ones follows by itself."""
    entry, page = await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)

    async def words_change(event: str) -> None:
        async with await psycopg.AsyncConnection.connect(h.worker_dsn) as conn:  # as another worker would
            await conn.execute("select set_config('app.job_case_id', %s, true)", (str(h.case_id),))
            words = await page_versions.stored_words(conn, h.crypto, h.case_id, page)
            await page_versions.new_text_version(conn, h.case_id, page, event, words, h.crypto)

    await words_change("ocr:1")
    real, calls = reader.invoke, 0

    async def invoke(request: ModelRequest) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            await words_change("ocr:2")
        return await real(request)

    monkeypatch.setattr(reader, "invoke", invoke)
    await run(h)
    assert calls == 2
    assert jobs_of(admin, h) == ["done", "done"]
    assert reads(admin, h) == {entry: ("read", "clear")}
