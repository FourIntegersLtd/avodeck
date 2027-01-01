"""Review findings on the lane wiring (work package P1f fixes): escalation, flags, figures and the missing tests.

The scripted model of `test_pipeline_lane_wiring`; tests that need the real kit's own lane handling use it in place
of the stand-in. Names are made up and messages name pages only (rule 6).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import psycopg
import pytest

from app.core.ai import mask
from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.errors import ProcessingPaused
from app.features.pipeline import extract, lane_extract, lane_report, lanes, words
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository import test_pipeline_support as support
from tests.repository.test_pipeline_lane_wiring import (
    RESULT,
    Broken,
    Model,
    Opener,
    _bad_words,
    _pointing,
    answer,
    lane_env,
    model_of,
    pages_in,
    reasons,
    reports,
    result_fact,
    rows,
    source_of,
)
from tests.repository.test_pipeline_support import Harness, facts_of
from tests.support.ai import NAME, response
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world

LANE3 = "anthropic.claude-opus-test-v1:0"


def analysis(h: Harness) -> list[dict[str, Any]]:
    return rows(
        h,
        "select a.reason from app.page_analysis a join app.pages p on p.id = a.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        h.case_id,
    )


def timings(h: Harness, stage: str) -> list[dict[str, Any]]:
    return rows(h, "select * from app.stage_timings where case_id = %s and stage = %s", h.case_id, stage)


def potassium(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    return [result_fact(page)]


# --- 6, 9, 10, 11: flags, reasons, pauses and tokens ---------------------------------------------------


class Once(Model):
    """The first ask (the call and the kit's own second try) has no usable answer; asked again, it answers."""

    failed = 0

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id == "T-07b" and self.failed < 2:
            self.failed += 1
            self.requests.append(request)
            return response({"pages": "no"})
        return await super().invoke(request)


async def test_a_page_whose_second_ask_succeeds_does_not_escalate(world: Opener) -> None:
    model = Once(potassium, source_of(LAUNCH))
    async with world(model, [RESULT]) as h:
        (report,) = reports(h)
        assert (reasons(report), report["lane_reached"], model.calls(2)) == (set(), 1, [])


async def test_a_lane_with_no_answer_keeps_why_the_first_was_refused(world: Opener) -> None:
    def script(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
        return [result_fact(page), _bad_words(page)[0]]

    model = Broken("error", "Potassium", script, source_of(LAUNCH), lanes_=(2,))
    async with world(model, [RESULT]) as h:
        assert [r["reason"] for r in analysis(h)] == ["not_in_words"]


class PausedOnTheSecondPage(Model):
    """Answers page 1 only; asked about page 2 alone, the model is unavailable."""

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id != "T-07b":
            return await super().invoke(request)
        self.requests.append(request)
        pages = pages_in(request.text)
        if len(pages) == 1:
            raise ProcessingPaused("cost_guard")
        first = pages[0]
        return response({"pages": [answer(first, [result_fact(first)], self.source)]})


async def test_an_answer_received_before_a_pause_is_judged_and_kept(
    world: Opener, monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection
) -> None:
    real = lane_extract._Run.store
    kept: list[int] = []

    async def watched(run: Any, pages: Any) -> Any:
        written = await real(run, pages)
        kept.extend(written)
        return written

    monkeypatch.setattr(lane_extract._Run, "store", watched)
    with pytest.raises(AssertionError):  # the job is left paused, which `world` refuses
        async with world(PausedOnTheSecondPage(potassium, source_of(LAUNCH)), [RESULT, RESULT]):
            pass
    assert kept == [1]


async def test_each_stage_row_owns_its_own_tokens(world: Opener) -> None:
    async with world(model_of(potassium), [RESULT]) as h:
        (lane,) = timings(h, "lane1")
        assert (lane["model_calls"], lane["pages"]) == (1, 1) and lane["input_tokens"] > 0
        assert [(r["model_calls"], r["input_tokens"]) for r in timings(h, "sort")] == [(0, 0)]


# --- 8, 14: a page break -------------------------------------------------------------------------------


OVER = [["Surgery note 12 Mar 2021", "Amlodipine 5 mg daily"], ["supply of 28 tablets"]]


def over_the_break(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    if "Amlodipine" in page.text:
        found = page.fact("prescription", drug="Amlodipine", dose="5 mg")
        return [{**found, "entry_anchor": found["record_anchor"]}]  # its entry starts on the second line
    return [page.fact("prescription", quantity="28")]


@pytest.mark.parametrize("backwards", [False, True], ids=["in page order", "later page first"])
async def test_a_fact_carried_over_a_page_break_takes_the_entry_it_continues(
    world: Opener, monkeypatch: pytest.MonkeyPatch, backwards: bool
) -> None:
    if backwards:  # the page after the break is stored first
        real = lane_extract._Run.store
        later_stored = asyncio.Event()

        async def in_reverse(run: Any, pages: Any) -> Any:
            numbers = [p.page_no for p in pages]
            if numbers == [1]:
                await asyncio.wait_for(later_stored.wait(), timeout=60)
            written = await real(run, pages)
            if numbers == [2]:
                later_stored.set()
            return written

        monkeypatch.setattr(lane_extract._Run, "store", in_reverse)
    one_page_a_call = lane_env(AI_EXTRACTION_BATCH_SIZE="1", BEDROCK_CONCURRENCY="4")
    async with world(model_of(over_the_break), OVER, settings=one_page_a_call) as h:
        found = {f["bundle_page_no"]: f for f in facts_of(h)}
        assert found[1]["entry_anchor"] != "p1w1"  # word IDs are each page's own: this one names page 1's second line
        assert found[2]["entry_anchor"] == found[1]["entry_anchor"]


# --- 14: second looks ----------------------------------------------------------------------------------


def sampled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: purpose == "qa")


async def test_a_blind_sample_goes_to_lane_2_and_is_counted_apart(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    sampled(monkeypatch)
    model = model_of(potassium)
    async with world(model, [RESULT]) as h:
        (report,) = reports(h)
        assert model.calls(2) and reasons(report) == {"qa_sample"}
        figures = lane_report.summarise([report])
        assert (figures["rates"]["qa_risk"], figures["rates"]["check_failure"]) == (1.0, 0.0)
        assert figures["router"] == {"sampled": 1, "sampled_with_more": 0}


async def test_a_blind_sample_whose_lane_2_failed_is_not_counted(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    sampled(monkeypatch)
    model = Broken("error", "Potassium", potassium, source_of(LAUNCH), lanes_=(2,))
    async with world(model, [RESULT]) as h:
        assert lane_report.summarise(reports(h))["router"] == {"sampled": 0, "sampled_with_more": 0}


# --- 12: a field the checks drop -----------------------------------------------------------------------


def dropping(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    real = extract.checked_fields

    def checked(*args: Any) -> dict[str, Any]:
        return {k: v for k, v in real(*args).items() if k != name}

    monkeypatch.setattr(extract, "checked_fields", checked)


async def test_a_new_stage_version_does_not_write_a_checked_fact_twice(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    dropping(monkeypatch, "unit")
    async with world(model_of(potassium), [RESULT]) as h:
        monkeypatch.setattr(lane_extract, "STAGE_VERSION", lane_extract.STAGE_VERSION + 1)
        await wiring.again(h)
        assert len(facts_of(h)) == 1


async def test_a_fact_that_loses_a_mandatory_field_to_the_checks_is_incomplete(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    dropping(monkeypatch, "value")
    async with world(model_of(potassium), [RESULT]) as h:
        (fact,) = facts_of(h)
        assert "incomplete" in fact["needs_resolution"]


# --- 15, 16: identifiers, exact reasons, the flag off --------------------------------------------------


async def test_a_field_pointed_at_a_name_is_not_stored(world: Opener) -> None:
    surname = NAME.split()[-1]

    def script(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
        anchor = page.first
        value = page.find("5.9")
        return [
            {
                "kind": "result",
                "clinician_role": None,
                "entry_anchor": anchor,
                "record_anchor": anchor,
                "fields": [{"name": "test", "word_ids": ids}, {"name": "value", "word_ids": value}],
            }
            for ids in (["p1w1", "p1w2"], ["p1w3", "p1w4"])
        ]

    lines = [[f"{NAME} A. {surname} potassium 5.9 mmol"]]
    async with world(model_of(script), lines, names=[NAME]) as h:
        stored = " ".join(f"{f['fields']}" for f in facts_of(h))
        assert facts_of(h) and surname not in stored and NAME.split()[0] not in stored


async def test_a_region_both_lanes_leave_open_is_unresolved_after_escalation(world: Opener) -> None:
    model = model_of(lambda lane, page: [], sweep=_pointing)
    async with world(model, [["Surgery note 12 Mar 2021", "Sodium 141 mmol"]]) as h:
        found = rows(
            h,
            "select r.reason from app.page_regions r join app.pages p on p.id = r.page_id"
            " where p.bundle_id = (select bundle_id from app.cases where id = %s) and r.superseded_at is null",
            h.case_id,
        )
        # the date line, which both lanes said holds nothing, and the line neither could settle
        assert sorted(r["reason"] for r in found) == ["no_fact", "unresolved_after_escalation"]


async def test_with_the_flag_off_there_are_no_lane_calls_rows_or_logs(
    world: Opener, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    asked: list[ModelRequest] = []

    class Flat(Model):
        async def invoke(self, request: ModelRequest) -> ModelResponse:
            asked.append(request)
            return response({"pages": [answer(p, [], self.source) for p in pages_in(request.text)]})

    async with world(Flat(potassium, source_of(LAUNCH)), [RESULT], settings={"AI_EXTRACTION_BATCH_SIZE": "1"}) as h:
        assert asked and all(r.task_id != "T-07s" and r.model_id not in wiring.LANE_IDS.values() for r in asked)
        bundle = "bundle_id = (select bundle_id from app.cases where id = %s)"
        for table in ("page_stage_results", "page_regions"):
            assert rows(h, f"select 1 from app.{table} where {bundle}", h.case_id) == [], table
        assert rows(h, "select 1 from app.processing_revisions where case_id = %s", h.case_id) == []
        assert all(timings(h, stage) == [] for stage in ("lane1", "lane2", "lane3", "sweep"))
        assert not [r for r in caplog.records if r.name.startswith("app.") and "lane" in r.getMessage()]


# --- 13, 14: the picture lane, on the real kit ---------------------------------------------------------


class Pictures(Model):
    """Lanes 1 and 2 give nothing usable; lane 3 reads the picture."""

    def lane(self, request: ModelRequest) -> int:
        return 3 if request.model_id == LANE3 else super().lane(request)

    def pictures(self) -> list[ModelRequest]:
        return [r for r in self.requests if r.image is not None]


def handwritten(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    return [result_fact(page)] if lane == 3 else [result_fact(page), _bad_words(page)[0]]


def three_lanes() -> dict[str, str]:
    env = lane_env()
    second = {k.replace("LANE2_", "LANE3_"): v for k, v in env.items() if k.startswith("BEDROCK_LANE2_")}
    return {**env, **second, "BEDROCK_LANE3_MODEL_ID": LANE3}


@pytest.fixture
def real_kit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(support, "AiKit", AiKit)
    monkeypatch.setattr(words, "HANDWRITTEN_SHARE", 0.0)  # every page counts as handwriting


@pytest.mark.usefixtures("real_kit")
async def test_a_handwritten_page_both_lanes_fail_on_is_read_from_its_masked_picture(world: Opener) -> None:
    model = Pictures(handwritten, source_of(LAUNCH))
    async with world(model, [RESULT], settings=three_lanes()) as h:
        (picture,) = model.pictures()
        assert picture.model_id == LANE3 and picture.image_sha256
        (report,) = reports(h)
        assert report["lane_reached"] == 3
        assert [lane["lane"] for lane in report["lanes"]] == [1, 2, 3]
        assert [v for f in facts_of(h) if (v := f["fields"].get("value"))] == ["5.9"]


@pytest.mark.usefixtures("real_kit")
async def test_without_lane_3_no_picture_is_sent(world: Opener) -> None:
    model = Pictures(handwritten, source_of(LAUNCH))
    async with world(model, [RESULT]) as h:
        (report,) = reports(h)
        assert model.pictures() == [] and report["lane_reached"] == 2


@pytest.mark.usefixtures("real_kit")
async def test_an_unsure_mask_sends_nothing(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsure(*args: Any, **kwargs: Any) -> Any:
        raise mask.MaskUnsafe("made up")

    monkeypatch.setattr(mask, "mask_page", unsure)
    model = Pictures(handwritten, source_of(LAUNCH))
    async with world(model, [RESULT], settings=three_lanes()) as h:
        (report,) = reports(h)
        assert model.pictures() == [] and [r for r in model.requests if r.model_id == LANE3] == []
        assert report["lane_reached"] == 2
