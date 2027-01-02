"""Second round of review findings on the lane wiring (work package P1f fixes, second round).

The scripted model of `test_pipeline_lane_wiring`. Names are made up and messages name pages only (rule 6).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelResponse
from app.core.ai.kit import AiKit
from app.core.config import PipelineBatchSettings as BatchSettings
from app.core.contracts import page_states
from app.core.contracts.pipeline import extract_page_text
from app.core.errors import ProcessingPaused
from app.features.pipeline import batches, lane_extract, lane_report, repo, words
from app.features.pipeline.batches import BatchRunClosed
from tests.repository import test_pipeline_lane_findings as findings
from tests.repository import test_pipeline_lane_fixes as fixes
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository import test_pipeline_support as support
from tests.repository.test_pipeline_lane_wiring import (
    RESULT,
    Model,
    Opener,
    _bad_words,
    _pointing,
    lane_env,
    model_of,
    reports,
    result_fact,
    rows,
    source_of,
)
from tests.repository.test_pipeline_reread import sealed_typing
from tests.repository.test_pipeline_support import Harness, facts_of
from tests.support.db import scope_for
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world
reads_typed_words = fixes.reads_typed_words
TYPED = fixes.TYPED


def live_regions(h: Harness) -> list[dict[str, Any]]:
    return rows(
        h,
        "select r.reason, r.word_ids from app.page_regions r join app.pages p on p.id = r.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and r.superseded_at is null",
        h.case_id,
    )


async def typed(h: Harness, text: str = TYPED) -> None:
    """The expert types out the first page, which reads its words again."""
    page_id = fixes.pages(h)[0]["id"]
    h.admin.execute(
        "update app.pages set unreadable = true, transcribed_by_expert_text = %s where id = %s",
        (await sealed_typing(h, page_id, text), page_id),
    )
    async with h.api_db.request(scope_for(h.expert)) as conn:
        await extract_page_text(conn, h.case_id, page_id)
    assert set((await h.drain(timeout=300)).values()) == {"done"}


def potassium(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    found = re.search(r"\b(5\.9|6\.4)\b", page.text)
    return [page.fact("result", test="Potassium", value=found.group(1), unit="mmol")] if found else []


# --- 1: stage results are kept, and only the current reading counts ------------------------------------


async def test_a_new_reading_supersedes_the_stage_results_without_removing_them(world: Opener) -> None:
    async with world(model_of(potassium), [RESULT]) as h:
        await typed(h)
        kept = rows(
            h,
            "select r.reading from app.page_stage_results r join app.pages p on p.id = r.page_id"
            " where p.bundle_id = (select bundle_id from app.cases where id = %s) and r.stage = 'extract'"
            " order by r.reading",
            h.case_id,
        )
        assert [r["reading"] for r in kept] == [1, 2]
        assert len(reports(h)) == 1  # the figures are the current reading's only


# --- 2: a checked fact is not written a second time over a new reading --------------------------------


@pytest.mark.parametrize(
    "check",
    [
        "status = 'verified'",
        "status = 'edited', fields = jsonb_set(fields, '{value}', '\"5.8\"')",
        "status = 'rejected'",
    ],
    ids=["verified", "edited", "refused"],
)
async def test_a_checked_fact_is_not_doubled_by_a_new_reading(world: Opener, check: str) -> None:
    async with world(model_of(potassium), [RESULT]) as h:
        h.admin.execute(f"update app.facts set {check} where case_id = %s", (h.case_id,))  # noqa: S608
        before = [(f["status"], f["fields"]) for f in facts_of(h)]
        await typed(h)
        assert [(f["status"], f["fields"]) for f in facts_of(h)] == before


async def test_a_refusal_does_not_block_a_new_fact_on_reused_word_ids(world: Opener) -> None:
    async with world(model_of(potassium), [RESULT]) as h:
        await typed(h)
        h.admin.execute("update app.facts set status = 'rejected' where case_id = %s", (h.case_id,))
        await typed(h, TYPED.replace("5.9", "6.4"))
        assert [f["fields"]["value"] for f in fixes.suggested(h)] == ["6.4"]


# --- 3: a pause keeps what was paid for --------------------------------------------------------------


class Paused(Model):
    """The model becomes unavailable for the calls `where` names."""

    def __init__(self, where: Callable[[int, ModelRequest], bool], script: wiring.Script) -> None:
        super().__init__(script, source_of(LAUNCH))
        self.where = where

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if self.where(self.lane(request), request):
            self.requests.append(request)
            raise ProcessingPaused("cost_guard")
        return await super().invoke(request)


@pytest.mark.parametrize(
    "task,lane,script",
    [
        ("T-07s", 1, lambda lane, page: [result_fact(page)]),
        ("T-07b", 2, lambda lane, page: [result_fact(page), _bad_words(page)[0]]),
    ],
    ids=["at the sweep", "at lane 2"],
)
async def test_a_pause_stores_the_answers_already_received(
    world: Opener, monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection, task: str, lane: int, script: Any
) -> None:
    real = lane_extract._Run.store
    kept: list[int] = []
    cases: list[Any] = []

    async def watched(run: Any, pages_: Any) -> Any:
        cases.append(run.ctx.case_id)
        written = await real(run, pages_)
        kept.extend(written)
        return written

    monkeypatch.setattr(lane_extract._Run, "store", watched)
    model = Paused(lambda n, r: r.task_id == task and n == lane, script)
    with pytest.raises(AssertionError):  # the job is left paused, which `world` refuses
        async with world(model, [RESULT]):
            pass
    assert kept == [1]
    bundle = "p.bundle_id = (select bundle_id from app.cases where id = %s)"
    if lane == 1:  # what was not asked is left open, with why
        found = admin.execute(
            f"select r.reason from app.page_regions r join app.pages p on p.id = r.page_id where {bundle}"  # noqa: S608
            " and r.superseded_at is null",
            (cases[0],),
        ).fetchall()
        assert ("not_asked",) in found
    else:  # the sweep was answered before the pause: the lane row records the second look that was due
        found = admin.execute(
            "select r.action::text, r.reasons::text[] from app.page_stage_results r"
            f" join app.pages p on p.id = r.page_id where {bundle} and r.stage = 'lane1'",  # noqa: S608
            (cases[0],),
        ).fetchall()
        assert [a for a, _ in found] == ["escalate"] and "rejected_share" in found[0][1]


# --- 4: a page break between two page batches --------------------------------------------------------


async def test_a_page_break_between_batches_is_linked_whichever_finishes_first(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = batches.plan

    def last_first(*args: Any, **kwargs: Any) -> list[batches.PlannedBatch]:
        planned = real(*args, **kwargs)
        return [replace(b, seq=other.seq) for b, other in zip(planned, reversed(planned), strict=True)]

    monkeypatch.setattr(batches, "plan", last_first)
    monkeypatch.setattr(
        wiring, "harness", partial(support.harness, batches=BatchSettings(pages=1, window=2, min_pages=0))
    )
    env = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(findings.over_the_break), findings.OVER, settings=env) as h:
        assert rows(h, "select 1 from app.pipeline_batches where case_id = %s and phase = 'sort'", h.case_id)
        found = {f["bundle_page_no"]: f for f in facts_of(h)}
        assert found[2]["entry_anchor"] == found[1]["entry_anchor"]


# --- 5: the last entry of the page itself -------------------------------------------------------------


THREE = [
    ["Surgery note 12 Mar 2021 seen in the clinic by the duty team today", "Amlodipine 5 mg daily"],
    ["supply of 28 tablets", "Metformin 500 mg daily"],
    ["supply of 56 tablets"],
]


def three(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    def own(**fields: str) -> dict[str, Any]:
        found = page.fact("prescription", 0, **fields)
        return {**found, "entry_anchor": found["record_anchor"]}

    if "Amlodipine" in page.text:
        return [own(drug="Amlodipine", dose="5 mg")]
    if "Metformin" in page.text:
        return [page.fact("prescription", quantity="28"), own(drug="Metformin", dose="500 mg")]
    return [page.fact("prescription", quantity="56")]


async def test_a_third_page_continues_the_entry_of_the_page_before_it(world: Opener) -> None:
    one = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(three), THREE, settings=one) as h:
        found = {(f["bundle_page_no"], f["fields"].get("drug") or f["fields"].get("quantity")): f for f in facts_of(h)}
        assert found[3, "56"]["entry_anchor"] == found[2, "Metformin"]["entry_anchor"]


# --- 6: regions of a reading that is gone ------------------------------------------------------------


async def test_regions_of_the_old_reading_go_even_when_the_new_one_fails(world: Opener) -> None:
    class Then(Model):
        failing = False

        async def invoke(self, request: ModelRequest) -> ModelResponse:
            if self.failing and request.task_id == "T-07b":
                raise RuntimeError("made-up failure")
            return await super().invoke(request)

    model = Then(lambda lane, page: [], source_of(LAUNCH), _pointing)
    async with world(model, [["Surgery note 12 Mar 2021", "Sodium 141 mmol"]]) as h:
        assert live_regions(h)
        model.failing = True
        await typed(h)
        assert [r for r in live_regions(h) if any(w.startswith("p") for w in r["word_ids"])] == []


# --- 7: lane 3 leaves what is settled ----------------------------------------------------------------


async def test_lane_3_leaves_a_region_both_text_lanes_said_holds_nothing(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(support, "AiKit", AiKit)
    monkeypatch.setattr(words, "HANDWRITTEN_SHARE", 0.0)
    model = findings.Pictures(findings.handwritten, source_of(LAUNCH))
    async with world(model, [RESULT], settings=findings.three_lanes()) as h:
        assert model.pictures()
        assert [r["reason"] for r in live_regions(h)] == ["no_fact"]  # the date line


# --- 8: a refused second look ------------------------------------------------------------------------


async def test_a_blind_sample_lane_2_refused_is_not_counted(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    findings.sampled(monkeypatch)

    class Refuses(Model):
        async def invoke(self, request: ModelRequest) -> ModelResponse:
            if request.task_id == "T-07b" and self.lane(request) == 2:
                raise ModelRequestRefused("made up")
            return await super().invoke(request)

    model = Refuses(potassium, source_of(LAUNCH))
    async with world(model, [["Potassium 5.9 mmol"]]) as h:
        (report,) = reports(h)
        assert [lane["lane"] for lane in report["lanes"]] == [1, 2]
        assert lane_report.summarise(reports(h))["router"] == {"sampled": 0, "sampled_with_more": 0}


# --- 9, 10, 11: linking ------------------------------------------------------------------------------


async def test_pages_stored_before_a_write_failed_are_still_linked(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
        return [] if "14 Mar" in page.text else findings.over_the_break(lane, page)

    real = repo.store_extraction
    failed: list[int] = []

    async def broken(conn: Any, case_id: Any, page_id: Any, **kwargs: Any) -> Any:
        cur = await conn.execute("select bundle_page_no from app.pages where id = %s", (page_id,))
        if (await cur.fetchone())[0] == 3 and not failed:
            failed.append(3)
            raise RuntimeError("made-up failure")
        return await real(conn, case_id, page_id, **kwargs)

    monkeypatch.setattr(repo, "store_extraction", broken)
    together = lane_env(AI_EXTRACTION_BATCH_SIZE="3")
    lines = [*findings.OVER, ["Surgery note 14 Mar 2021"]]
    async with world(model_of(script), lines, settings=together) as h:
        found = {f["bundle_page_no"]: f for f in facts_of(h)}
        assert failed and found[2]["entry_anchor"] == found[1]["entry_anchor"]


async def test_linking_takes_the_revision_lock_for_each_page(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    real_link, real_lock, real_before = (
        lane_extract._Run.link,
        page_states.lock_bundle_revisions,
        repo.previous_page_facts,
    )
    linking, events = [False], list[str]()

    async def lock(conn: Any) -> None:
        events.extend("L" if linking[0] else "")
        await real_lock(conn)

    async def before(*args: Any) -> Any:
        events.append("P")
        return await real_before(*args)

    async def link(run: Any) -> None:
        linking[0] = True
        try:
            await real_link(run)
        finally:
            linking[0] = False

    monkeypatch.setattr(page_states, "lock_bundle_revisions", lock)
    monkeypatch.setattr(lane_extract._Run, "link", link)
    monkeypatch.setattr(repo, "previous_page_facts", before)
    one = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(three), THREE, settings=one):
        assert events.count("P") >= 2 and "PP" not in "".join(events)  # no two pages under one lock


async def test_a_closed_run_while_linking_does_not_hide_the_first_error(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_store, real_run = lane_extract._Run.store, lane_extract.extract_by_lanes
    raised: list[str] = []
    failed: list[bool] = []

    async def store(run: Any, pages_: Any) -> Any:
        if not failed:
            failed.append(True)
            raise RuntimeError("made-up failure")
        return await real_store(run, pages_)

    async def link(run: Any) -> None:
        if len(failed) == 1:
            failed.append(True)
            raise BatchRunClosed

    async def watched(*args: Any) -> Any:
        try:
            return await real_run(*args)
        except Exception as exc:
            raised.append(type(exc).__name__)
            raise

    monkeypatch.setattr(lane_extract._Run, "store", store)
    monkeypatch.setattr(lane_extract._Run, "link", link)
    monkeypatch.setattr(lane_extract, "extract_by_lanes", watched)
    async with world(model_of(potassium), [RESULT]):
        assert raised == ["RuntimeError"]


# --- the flag off ------------------------------------------------------------------------------------


async def test_with_the_flag_off_facts_carry_nothing_of_the_lanes(world: Opener) -> None:
    class Flat(Model):
        async def invoke(self, request: ModelRequest) -> ModelResponse:
            from tests.support.ai import response

            pages_ = wiring.pages_in(request.text)
            found = []
            for p in pages_:
                fact: dict[str, Any] = {
                    "kind": "result",
                    "clinician_role": None,
                    "fields": {},
                    "value": "5.9",
                    "word_ids": p.find("5.9"),
                }
                found.append({**wiring.answer(p, [fact], self.source), "printed_dates": []})
            return response({"pages": found})

    async with world(Flat(potassium, source_of(LAUNCH)), [RESULT], settings={"AI_EXTRACTION_BATCH_SIZE": "1"}) as h:
        found = rows(h, "select * from app.facts where case_id = %s", h.case_id)
        assert found
        for fact in found:
            assert fact["occurrence_id"] is None and fact["entry_anchor"] is None
            assert fact["field_word_ids"] == {} and fact["alternate_word_ids"] == {}
            assert fact["conflict_word_ids"] == {} and fact["answer_ids"] == [] and fact["needs_resolution"] == []
