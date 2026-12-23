"""A two-digit year is read back from the latest date printed in full anywhere in the bundle. That date is fixed
from the pages' own words before the sort asks anything, so what has finished by the time a page is read (or
which page finished first) never changes a stored date."""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import pytest

from app.core.ai.kit import AiKit
from app.core.ai.recordings import FixtureStore
from app.core.config import PipelineBatchSettings
from app.core.config import ProviderLimits as Limits
from app.core.db import Database
from app.core.pdf import embedded_words, split_pages
from app.features import pipeline
from app.features.pipeline.wiring import current
from tests.repository.test_pipeline_extract import _wordy_lines, storage  # noqa: F401
from tests.repository.test_pipeline_kit_limits import LimitedKit, opened_args  # noqa: F401
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import ScriptedBedrock, cell
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

FILLER = 4
PAGES = FILLER + 2
READ_AS = (dt.date(2015, 3, 12), "printed_century")  # "12.3.15" in a bundle that runs to 2019


async def process(
    opened_args: tuple[Any, ...],  # noqa: F811
    *,
    calls_at_once: int,
    latest_first: bool = False,
    batches: PipelineBatchSettings | None = None,
) -> tuple[LimitedKit, list[tuple[dt.date | None, str | None]], list[dt.date | None]]:
    """A bundle with one page that prints "12.3.15" (beside an older date in full), one page that prints the
    bundle's latest date, and filler with a date still to come. Returns the kit, what was stored for the
    two-digit page's facts, and the latest date any page-batch run was planned with."""
    tmp_path, admin, api_db, worker_dsn, auth_env, seed, case_storage = opened_args
    two_digit = [*_wordy_lines(8), "Seen 02/03/2005 about the visit of 12.3.15"]
    latest = [*_wordy_lines(8), "Reviewed 14/06/2019 in clinic"]
    filler = [[*_wordy_lines(8), "Next recall due 01/01/2090"] for _ in range(FILLER)]
    middle = [latest, two_digit] if latest_first else [two_digit, latest]
    pages = [middle[0], *filler, middle[1]]
    wanted_page = pages.index(two_digit) + 1
    document = text_pdf(pages)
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
        batches=batches,
    ) as h:
        sized = Database(worker_dsn, max_size=20)
        await sized.open()
        h.worker_db = sized
        kit = LimitedKit(
            AiKit(cell(AI_EXTRACTION_BATCH_SIZE="10"), ScriptedBedrock([])),
            Limits(1000, 1, 8000, calls_at_once),
            words,
            hold_until=calls_at_once,
        )
        try:
            with pipeline.wiring.use(dataclasses.replace(current(), kit=kit)):  # type: ignore[arg-type]
                await h.upload(document)
                finished = await h.drain(timeout=300)
        finally:
            await sized.close()
        assert set(finished.values()) == {"done"}
        stored = [(f["event_date"], f["date_basis"]) for f in facts_of(h) if f["bundle_page_no"] == wanted_page]
        planned = h.admin.execute("select date_anchor from app.pipeline_runs where case_id = %s", (case_id,))
        return kit, stored, [row[0] for row in planned.fetchall()]


@pytest.mark.parametrize("latest_first", [False, True])
@pytest.mark.parametrize("calls_at_once", [1, PAGES])
async def test_a_two_digit_year_is_read_the_same_whatever_has_finished_first(
    opened_args: tuple[Any, ...],  # noqa: F811
    calls_at_once: int,
    latest_first: bool,
) -> None:
    kit, stored, _ = await process(opened_args, calls_at_once=calls_at_once, latest_first=latest_first)
    assert kit.peak == calls_at_once  # with PAGES at once, every page was loaded before any had finished
    assert stored == [READ_AS]


async def test_a_page_batch_run_is_planned_with_the_latest_date_on_the_pages_words(
    opened_args: tuple[Any, ...],  # noqa: F811
) -> None:
    settings = PipelineBatchSettings(pages=2, window=3, min_pages=1)
    _, stored, planned = await process(opened_args, calls_at_once=1, batches=settings)
    assert planned == [dt.date(2019, 6, 14)]
    assert stored == [READ_AS]
