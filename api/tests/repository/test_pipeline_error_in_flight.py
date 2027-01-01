"""One page's model call failing part-way through the sort starts nothing new, lets the calls already made
finish, records them and stores their pages, and then fails the job's attempt with that error."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelResponse
from app.core.ai.kit import AiKit
from app.core.ai.recordings import FixtureStore
from app.core.config import ProviderLimits as Limits
from app.core.db import Database
from app.core.pdf import embedded_words, split_pages
from tests.repository.test_pipeline_extract import _wordy_lines, storage  # noqa: F401
from tests.repository.test_pipeline_kit_limits import LimitedKit, opened_args  # noqa: F401
from tests.repository.test_pipeline_pause_in_flight import after, watch_bounded
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import ScriptedBedrock, cell, response
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

PAGES = 12
AT_ONCE = 4


class WhenAttemptFails(logging.Handler):
    """Runs `then` as the job reports its first attempt failed: that attempt's calls are all over and the retry has
    not started. A retry's own calls reach the model in no fixed order, so they cannot mark that moment."""

    def __init__(self, then: Callable[[], None]) -> None:
        super().__init__(logging.WARNING)
        self.then = then

    def emit(self, record: logging.LogRecord) -> None:
        if "failed on attempt 1:" in record.getMessage():
            self.then()


class FailingBedrock(ScriptedBedrock):
    """Page 1's first call is refused once pages 2-4 are in flight; they are answered once the error has reached
    `bounded`. Page 2's first answer has no facts, so it is owed a second ask."""

    def __init__(self, words: dict[int, Any], failed: asyncio.Event) -> None:
        super().__init__([RuntimeError("answered below")])
        self.answers = LimitedKit(AiKit(cell(), ScriptedBedrock([])), Limits(1000, 1, 8000, AT_ONCE), words)
        self.failed = failed
        self.snapshot: Callable[[], tuple[list[int], int, bool]] = lambda: ([], 0, False)  # set once the run exists
        self.asked: Counter[int] = Counter()
        self.in_flight = asyncio.Event()
        self.at_retry: Any = None

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        (number,) = (int(n) for n in re.findall(r"=== PAGE (\d+) ===", request.text))
        first = self.asked[number] == 0
        self.asked[number] += 1
        if first and number <= AT_ONCE:
            if sum(1 for n in self.asked if 1 < n <= AT_ONCE) == AT_ONCE - 1:
                self.in_flight.set()
            if number == 1:
                await asyncio.wait_for(self.in_flight.wait(), timeout=30)
                raise ModelRequestRefused("ValidationException")
            await after(self.failed)
        answer = await self.answers.run_detached(None, None, SimpleNamespace(max_tokens=0), text=request.text)
        if first and number == 2:
            answer["pages"][0]["facts"] = []
        return response(answer)


async def test_an_error_keeps_the_calls_in_flight_and_starts_no_more(
    opened_args: tuple[Any, ...],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tmp_path, admin, api_db, worker_dsn, auth_env, seed, case_storage = opened_args
    document = text_pdf([_wordy_lines(8) for _ in range(PAGES)])
    words = {n: embedded_words(p).words for n, p in enumerate(split_pages(document), start=1)}
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())

    def recorded_calls() -> int:
        row = admin.execute(
            "select count(*) from app.ai_calls where case_id = %s and task_id = 'T-07b'", (case_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    bedrock = FailingBedrock(words, watch_bounded(monkeypatch, ModelRequestRefused))

    def attempt_failed() -> None:
        bedrock.at_retry = (Counter(bedrock.asked), *bedrock.snapshot())

    watcher = WhenAttemptFails(attempt_failed)
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=case_storage,
        expert=expert,
        case_id=case_id,
        ocr_store=FixtureStore(tmp_path / "nothing-recorded"),
        bedrock=bedrock,
        settings={"BEDROCK_CONCURRENCY": str(AT_ONCE)},
    ) as h:
        bedrock.snapshot = lambda: (
            [f["bundle_page_no"] for f in facts_of(h)],
            recorded_calls(),
            "failed on attempt 1: ModelRequestRefused" in caplog.text,
        )
        sized = Database(worker_dsn, max_size=20)
        await sized.open()
        h.worker_db = sized
        logging.getLogger("app.jobs").addHandler(watcher)
        try:
            with caplog.at_level(logging.WARNING, logger="app.core.jobs"):
                await h.upload(document)
                await h.drain()
        finally:
            logging.getLogger("app.jobs").removeHandler(watcher)
            await sized.close()
        at_end = [f["bundle_page_no"] for f in facts_of(h)]

    asked, stored, calls, attempt_over = bedrock.at_retry
    assert attempt_over  # no call of any kind, a second ask included, between the error and the retry
    assert stored == [3, 4]  # both calls in flight were stored; page 2 is still owed its second ask
    assert calls == 3  # pages 2, 3 and 4 are on record, so the cost guard counts them
    assert asked == Counter([1, 2, 3, 4])  # nothing new, and no second ask, after the error
    assert "failed on attempt 1: ModelRequestRefused" in caplog.text
    assert bedrock.asked[3] == bedrock.asked[4] == 1  # paid for once
    assert at_end == list(range(1, PAGES + 1))
