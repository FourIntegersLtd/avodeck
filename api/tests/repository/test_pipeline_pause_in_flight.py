"""A pause part-way through the sort starts nothing new, lets the calls already made finish and stores their
pages, so nothing that was paid for is thrown away and asked again when the job carries on."""

from __future__ import annotations

import asyncio
import dataclasses
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import pytest

from app.core.ai.kit import AiKit
from app.core.ai.recordings import FixtureStore
from app.core.config import ProviderLimits as Limits
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.pdf import embedded_words, split_pages
from app.features import pipeline
from app.features.pipeline import service
from app.features.pipeline.wiring import current
from tests.repository.test_pipeline_extract import _wordy_lines, storage  # noqa: F401
from tests.repository.test_pipeline_kit_limits import LimitedKit, opened_args  # noqa: F401
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import ScriptedBedrock, cell
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

PAGES = 12


def watch_bounded(monkeypatch: pytest.MonkeyPatch, kind: type[Exception]) -> asyncio.Event:
    """An event set the moment a `kind` raised by one item's work reaches `service.bounded`."""
    reached = asyncio.Event()
    real: Any = service.bounded

    async def watched(
        items: Sequence[Any], work: Callable[[Any], Awaitable[None]], *args: Any, **kwargs: Any
    ) -> None:
        async def one(item: Any) -> None:
            try:
                await work(item)
            except kind:
                reached.set()
                raise

        await real(items, one, *args, **kwargs)

    monkeypatch.setattr(service, "bounded", watched)
    return reached


async def after(reached: asyncio.Event) -> None:
    """Returns once `reached` is set and whatever `bounded` does about it has happened: the turns of the event
    loop let a cancellation land on the waiting caller before it goes on. No clock is involved."""
    await asyncio.wait_for(reached.wait(), timeout=30)
    for _ in range(10):
        await asyncio.sleep(0)


class PausingKit(LimitedKit):
    """The first call about page `pauses_on` is refused with `cost_guard` once every other first call is in
    flight; those are answered once the pause has reached `bounded` (`paused`). A page in `thin` gets an answer
    with no facts the first time."""

    def __init__(
        self, *args: Any, paused: asyncio.Event, pauses_on: int, calls_at_once: int, thin: tuple[int, ...] = ()
    ) -> None:
        super().__init__(*args)
        self.paused = paused
        self.pauses_on = pauses_on
        self.calls_at_once = calls_at_once
        self.thin = thin
        self.asked: Counter[int] = Counter()
        self.all_in_flight = asyncio.Event()

    async def run_detached(self, database: Any, case_id: Any, task: Any, **kwargs: Any) -> dict[str, Any]:
        (number,) = (int(n) for n in re.findall(r"=== PAGE (\d+) ===", kwargs["text"]))
        first = self.asked[number] == 0
        self.asked[number] += 1
        if first:
            if sum(1 for n in self.asked if n != self.pauses_on) == self.calls_at_once - 1:
                self.all_in_flight.set()
            if number == self.pauses_on:
                await asyncio.wait_for(self.all_in_flight.wait(), timeout=30)
                raise ProcessingPaused("cost_guard")
            await after(self.paused)
        answer = await super().run_detached(database, case_id, task, **kwargs)
        if first and number in self.thin:
            answer["pages"][0]["facts"] = []
        return answer


async def pause_then_carry_on(
    opened_args: tuple[Any, ...],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    *,
    thin: tuple[int, ...] = (),
) -> tuple[PausingKit, list[int], Counter[int], list[int]]:
    """Sorts 12 pages, one call each, all at once, pausing on page 1; then carries the job on. Returns the kit,
    the pages with facts while paused, the calls made by then, and the pages with facts at the end."""
    tmp_path, admin, api_db, worker_dsn, auth_env, seed, case_storage = opened_args
    document = text_pdf([_wordy_lines(8) for _ in range(PAGES)])
    words = {n: embedded_words(p).words for n, p in enumerate(split_pages(document), start=1)}
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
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
        bedrock=ScriptedBedrock([RuntimeError("the stand-in kit answers; Bedrock is not asked")]),
        names=[],
        dates_of_birth=[],
        batch_size="10",
    ) as h:
        sized = Database(worker_dsn, max_size=20)
        await sized.open()
        h.worker_db = sized
        kit = PausingKit(
            AiKit(cell(AI_EXTRACTION_BATCH_SIZE="10"), ScriptedBedrock([])),
            Limits(1000, 1, 8000, PAGES),
            words,
            paused=watch_bounded(monkeypatch, ProcessingPaused),
            pauses_on=1,
            calls_at_once=PAGES,
            thin=thin,
        )
        try:
            with pipeline.wiring.use(dataclasses.replace(current(), kit=kit)):  # type: ignore[arg-type]
                await h.upload(document)
                await h.drain()
                assert h.admin.execute(
                    "select status, error_code from app.jobs where case_id = %s and kind = 'process_bundle'",
                    (case_id,),
                ).fetchall() == [("paused", "cost_guard")]
                stored = [f["bundle_page_no"] for f in facts_of(h)]
                asked = Counter(kit.asked)
                await h.enqueue("process_bundle")
                await h.drain()
        finally:
            await sized.close()
        return kit, stored, asked, [f["bundle_page_no"] for f in facts_of(h)]


async def test_calls_in_flight_at_a_pause_are_stored_and_not_asked_again(
    opened_args: tuple[Any, ...],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit, stored, asked, at_end = await pause_then_carry_on(opened_args, monkeypatch)
    every = list(range(1, PAGES + 1))
    assert stored == every[1:]  # every call that was in flight finished, and its page was stored
    assert asked == Counter(every)
    assert kit.asked == Counter(every) + Counter([1])  # only the refused page is asked again
    assert at_end == every


async def test_a_page_owed_a_second_ask_at_a_pause_is_left_to_be_read_again(
    opened_args: tuple[Any, ...],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Page 2's answer has no facts, so it would be asked once more: that call is not started after the pause,
    and the page is not stored as finished without it."""
    kit, stored, asked, at_end = await pause_then_carry_on(opened_args, monkeypatch, thin=(2,))
    every = list(range(1, PAGES + 1))
    assert stored == every[2:]
    assert asked == Counter(every)
    assert kit.asked == Counter(every) + Counter([1, 2])
    assert at_end == every
