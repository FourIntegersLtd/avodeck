"""Extraction follows the model kit's own per-provider limits (ADR 0036): how many pages go in one call, the
answer size asked for, how many calls run at once, and a re-split onto Bedrock when the direct API fails on a
call too big for it. The kit here wraps the real one, with limits and failures scripted."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import re
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.ai.kit import AiKit, TooLargeForFallback
from app.core.ai.recordings import FixtureStore
from app.core.config import ProviderLimits as Limits
from app.core.db import Database, job_checkouts
from app.core.packs import default_library
from app.core.pdf import embedded_words, split_pages
from app.core.storage import CaseFileStorage
from app.features import pipeline
from app.features.pipeline import extract, service
from app.features.pipeline.wiring import current
from tests.repository.test_pipeline_extract import _open, _wordy_lines, storage  # noqa: F401
from tests.repository.test_pipeline_support import Harness, facts_of, text_pdf
from tests.support.ai import ScriptedBedrock, cell
from tests.support.checkouts import CheckoutSpy
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

PAGES = 12
POOL = 20  # the worker's connection pool for these runs (the harness's own holds four)
RESERVE = 2  # connections kept free for heartbeats, progress writes and the job's own transaction


class LimitedKit:
    """Answers every page it is asked about with one fact covering the page's words, and records each call."""

    def __init__(
        self,
        real: AiKit,
        limits: Limits,
        words: dict[int, Any],
        *,
        primary_fails_above: int | None = None,
        hold_until: int | None = None,
    ) -> None:
        self.settings = real.settings
        self.primary_limits = limits
        self.words = words
        self.primary_fails_above = primary_fails_above
        self.calls: list[tuple[str | None, list[int], int]] = []  # provider, page numbers, max_tokens
        self.in_flight = 0
        self.peak = 0
        self.hold_until = hold_until  # no call is answered until this many are in flight together (or 5 s pass)
        self.held = asyncio.Event()

    async def run_detached(self, database: Any, case_id: Any, task: Any, **kwargs: Any) -> dict[str, Any]:
        provider = kwargs.get("provider")
        numbers = [int(n) for n in re.findall(r"=== PAGE (\d+) ===", kwargs["text"])]
        self.calls.append((provider, numbers, task.max_tokens))
        if provider is None and self.primary_fails_above is not None and len(numbers) > self.primary_fails_above:
            raise TooLargeForFallback(pages_per_call=self.primary_fails_above)
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            if self.hold_until is not None:
                if self.in_flight >= self.hold_until:
                    self.held.set()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.held.wait(), timeout=5)
                self.held.set()  # one timeout releases every call, so a failing run ends quickly
            await asyncio.sleep(0.05)
        finally:
            self.in_flight -= 1
        pack = default_library().combine(*LAUNCH.codes)
        source = pack.source_types()[-1]["key"]
        kind = pack.fact_kinds()[-1]["key"]
        pages = []
        for number in numbers:
            words = self.words[number]
            fact = {
                "kind": kind,
                "clinician_role": None,
                "fields": {},
                "value": " ".join(w.text for w in words),
                "word_ids": [w.id for w in words],
            }
            pages.append(
                {
                    "page_no": number,
                    "source_type": source,
                    "printed_dates": [],
                    "facts": [fact],
                    "references_out": [],
                    "availability_evidence": [],
                    "actions_requested_of_clinician": [],
                    "entries": [
                        {
                            "kind": pack.entry_kinds()[0]["key"],
                            "first_word_id": words[0].id,
                            "last_word_id": words[-1].id,
                            "author_role": None,
                            "specialty": None,
                        }
                    ],
                }
            )
        return {"pages": pages}


def pool_opened(database: Database) -> None:
    """Called with each run's worker pool before anything is loaded (`database_work_around_calls` replaces it)."""


async def run(
    opened_args: tuple[Any, ...],
    limits: Limits,
    *,
    primary_fails_above: int | None = None,
    pages: int = PAGES,
    pool: int = POOL,
    hold_until: int | None = None,
) -> tuple[LimitedKit, Harness, dict[str, str]]:
    tmp_path, admin, api_db, worker_dsn, auth_env, seed, case_storage = opened_args
    document = text_pdf([_wordy_lines(8) for _ in range(pages)])
    words = {n: embedded_words(p).words for n, p in enumerate(split_pages(document), start=1)}
    opened = await _open(
        LAUNCH,
        FixtureStore(tmp_path / "nothing-recorded"),
        ScriptedBedrock([RuntimeError("the stand-in kit answers; Bedrock is not asked")]),
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        seed=seed,
        storage=case_storage,
        batch_size="10",
    )
    async with opened as h:
        sized = Database(worker_dsn, max_size=pool)
        await sized.open()
        h.worker_db = sized
        pool_opened(sized)
        kit = LimitedKit(
            AiKit(cell(AI_EXTRACTION_BATCH_SIZE="10"), ScriptedBedrock([])),
            limits,
            words,
            primary_fails_above=primary_fails_above,
            hold_until=hold_until,
        )
        try:
            with pipeline.wiring.use(dataclasses.replace(current(), kit=kit)):  # type: ignore[arg-type]
                await h.upload(document)
                finished = await h.drain()
        finally:
            await sized.close()
        return kit, h, finished


@pytest.fixture
async def opened_args(
    tmp_path: Path,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,  # noqa: F811
) -> AsyncIterator[tuple[Any, ...]]:
    yield (tmp_path, admin, api_db, worker_dsn, auth_env, seed, storage)


def database_work_around_calls(monkeypatch: pytest.MonkeyPatch) -> list[CheckoutSpy]:
    """Each call also checks out a connection before and after the model answers, as the real kit does, and the
    job's limited checkouts are counted, from the first page loaded. The list holds the run's spy."""
    spies: list[CheckoutSpy] = []

    def watch(database: Database) -> None:
        spies.append(CheckoutSpy(database).install(monkeypatch))

    monkeypatch.setattr(sys.modules[__name__], "pool_opened", watch)
    answer = LimitedKit.run_detached

    async def with_database_work(self: LimitedKit, database: Database, case_id: Any, task: Any, **kwargs: Any) -> Any:
        async with database.job(case_id) as conn:
            await conn.execute("select pg_sleep(0.02)")
        found = await answer(self, database, case_id, task, **kwargs)
        async with database.job(case_id) as conn:
            await conn.execute("select pg_sleep(0.02)")
        return found

    monkeypatch.setattr(LimitedKit, "run_detached", with_database_work)
    return spies


def sizes(kit: LimitedKit, provider: str | None) -> list[int]:
    return sorted(len(pages) for who, pages, _ in kit.calls if who == provider and pages)


async def test_a_call_holds_at_most_the_primary_providers_pages_per_call(opened_args: tuple[Any, ...]) -> None:
    kit, h, finished = await run(opened_args, Limits(1000, 5, 8000, 200))
    assert set(finished.values()) == {"done"}
    assert sizes(kit, None) == [2, 5, 5]  # 12 pages, configured size 10, the provider's limit 5
    assert len(facts_of(h)) == PAGES


async def test_the_answer_size_asked_for_is_the_primary_providers_limit(opened_args: tuple[Any, ...]) -> None:
    kit, _, _ = await run(opened_args, Limits(1000, 5, 8000, 200))
    assert {tokens for _, _, tokens in kit.calls} == {8000}


async def test_calls_run_as_many_at_once_as_the_primary_provider_allows(opened_args: tuple[Any, ...]) -> None:
    kit, _, _ = await run(opened_args, Limits(1000, 2, 8000, 4))
    assert len(kit.calls) == 6
    assert kit.peak == 4


async def test_a_call_too_big_for_the_fallback_is_resplit_and_asked_of_bedrock(opened_args: tuple[Any, ...]) -> None:
    kit, h, finished = await run(opened_args, Limits(1000, 5, 8000, 3), primary_fails_above=2)
    assert set(finished.values()) == {"done"}
    assert sizes(kit, "bedrock") == [1, 1, 2, 2, 2, 2]  # two 5-page calls re-split at 2; the 2-page call fit
    assert len(facts_of(h)) == PAGES  # no page lost
    assert {tokens for who, _, tokens in kit.calls if who == "bedrock"} == {extract.BATCH_MAX_TOKENS}


def test_a_kit_limit_replaces_the_fixed_batch_size_without_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    assert extract.pages_per_call(10, 5) == 5
    assert extract.pages_per_call(3, 5) == 3
    assert extract.pages_per_call(10) == extract.MAX_PAGES_PER_CALL
    assert [r for r in caplog.records if r.levelname == "WARNING" and "5" in r.getMessage()] == []


def test_a_bedrock_sized_limit_keeps_the_fixed_ten_page_cap(caplog: pytest.LogCaptureFixture) -> None:
    assert extract.pages_per_call(20, 10) == 10  # Bedrock as primary, size 20 configured: 16,000 tokens out
    assert extract.pages_per_call(20, 50) == extract.MAX_PAGES_PER_CALL
    assert extract.pages_per_call(10, 5) == 5


async def test_calls_in_flight_are_the_providers_limit_whatever_the_pool_and_the_step_log_says_so(
    opened_args: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    spies = database_work_around_calls(monkeypatch)
    kit, _, finished = await run(opened_args, Limits(1000, 1, 8000, 24), pages=30, hold_until=24)
    assert set(finished.values()) == {"done"}
    assert len(kit.calls) == 30
    assert kit.peak == 24, "more than the pool less its reserve, and exactly the provider's limit"
    assert 0 < spies[0].peak <= POOL - RESERVE, f"{spies[0].peak} connections held at once"
    assert spies[0].nested == 0, "a task took a second connection while it held one"
    starts = [r.getMessage() for r in caplog.get_records("call") if "step=sort event=start" in r.getMessage()]
    assert starts and "concurrency=24" in starts[0]


async def test_a_smaller_worker_pool_means_fewer_database_checkouts_not_fewer_calls(
    opened_args: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    spies = database_work_around_calls(monkeypatch)
    after: list[asyncio.Semaphore | None] = []
    duplicates = service._duplicates

    async def next_step(ctx: Any, services: Any) -> None:
        after.append(job_checkouts.get())
        await duplicates(ctx, services)

    monkeypatch.setattr(service, "_duplicates", next_step)
    kit, _, finished = await run(opened_args, Limits(1000, 1, 8000, 200), pages=20, pool=6, hold_until=20)
    assert set(finished.values()) == {"done"}
    assert kit.peak == 20, "every call in flight together on a pool of 6"
    assert spies[0].total >= 2 * 20
    assert spies[0].peak == 6 - RESERVE, "the load reached the bound and never passed it"
    assert spies[0].nested == 0
    assert after == [None], "the limit outlived the sort step"
    starts = [r.getMessage() for r in caplog.get_records("call") if "step=sort event=start" in r.getMessage()]
    assert starts and "concurrency=200" in starts[0]


async def test_a_tiny_worker_pool_keeps_the_providers_calls_and_one_database_checkout_at_a_time(
    opened_args: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    spies = database_work_around_calls(monkeypatch)
    kit, _, finished = await run(opened_args, Limits(1000, 2, 8000, 200), pool=1, hold_until=6)
    assert set(finished.values()) == {"done"}
    assert kit.peak == 6, "12 pages at two to a call: all six calls in flight together"
    assert spies[0].peak == 1
    assert spies[0].nested == 0
