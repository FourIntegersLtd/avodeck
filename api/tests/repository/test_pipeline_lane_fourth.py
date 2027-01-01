"""Fourth round of review findings on the lane wiring (work package P1f fixes, fourth round).

The scripted model of `test_pipeline_lane_wiring`. Names are made up and messages name pages only (rule 6).
"""

from __future__ import annotations

import re
from functools import partial
from typing import Any

import psycopg
import pytest

from app.core.config import PipelineBatchSettings as BatchSettings
from app.core.contracts import page_states
from app.features.pipeline import batches, lane_extract, repo
from tests.repository import test_pipeline_lane_findings as findings
from tests.repository import test_pipeline_lane_fixes as fixes
from tests.repository import test_pipeline_lane_second as second
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository import test_pipeline_support as support
from tests.repository.test_pipeline_lane_wiring import (
    RESULT,
    Opener,
    _bad_words,
    lane_env,
    model_of,
    result_fact,
)
from tests.repository.test_pipeline_support import facts_of

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world
reads_typed_words = fixes.reads_typed_words
typed = second.typed
BUNDLE = "p.bundle_id = (select bundle_id from app.cases where id = %s)"


def ranged(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    """Potassium, with the normal range where the page prints one; sodium beside it where it is there."""
    found = []
    if "5.9" in page.text:
        fields: dict[str, Any] = {"test": "Potassium", "value": "5.9", "unit": "mmol"}
        if "3.5-5.3" in page.text:
            fields["reference_range"] = "3.5-5.3"
        found.append(page.fact("result", **fields))
    if "141" in page.text:
        found.append(page.fact("result", test="Sodium", value="141"))
    return found


# --- 1: a checked fact is not doubled ----------------------------------------------------------------


@pytest.mark.parametrize(
    "again,words",
    [
        ("Serum Potassium 5.9 mmol 3.5-5.3", {"test": ["e2"], "value": ["e3"], "unit": ["e4"]}),
        ("Potassium serum 5.9 mmol 3.5-5.3", None),  # the run of words is broken: the fact is flagged, not moved
    ],
    ids=["words moved", "words broken up"],
)
async def test_a_verified_fact_is_not_doubled_by_an_answer_that_adds_a_field(
    world: Opener, again: str, words: dict[str, list[str]] | None
) -> None:
    async with world(model_of(ranged), [RESULT]) as h:
        await typed(h, "Potassium 5.9 mmol")
        h.admin.execute("update app.facts set status = 'verified' where case_id = %s and status = 'suggested'",
                        (h.case_id,))  # fmt: skip
        checked = [f for f in facts_of(h) if f["status"] == "verified"]
        await typed(h, again)
        now = [f for f in facts_of(h) if f["status"] != "rejected"]
        assert [(f["status"], f["fields"]) for f in now] == [(f["status"], f["fields"]) for f in checked]
        if words:
            assert now[0]["field_word_ids"] == words


async def test_two_different_results_on_one_page_stay_two_facts(world: Opener) -> None:
    async with world(model_of(ranged), [RESULT]) as h:
        h.admin.execute("update app.facts set status = 'verified' where case_id = %s", (h.case_id,))
        await typed(h, "Serum Potassium 5.9 mmol Sodium 141 mmol")
        now = [f for f in facts_of(h) if f["status"] != "rejected"]
        assert sorted(f["fields"]["value"] for f in now) == ["141", "5.9"]


# --- 2: a link between pages is not lost -------------------------------------------------------------


def entry_over_pages(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    if "Amlodipine" in page.text:
        return findings.over_the_break(lane, page)
    if "10 mg" in page.text:  # a field page 2 does not hold, so nothing is held differently
        return [page.fact("prescription", dose="10 mg")]
    return [page.fact("prescription", quantity="28")]


THREE = [*findings.OVER, ["strength 10 mg"]]
TYPED_FIRST = "Surgery note 12 Mar 2021 seen today Amlodipine 5 mg daily"


def anchors(h: Any) -> dict[int, str]:
    return {f["bundle_page_no"]: f["entry_anchor"] for f in facts_of(h) if f["status"] != "rejected"}


async def test_a_first_page_typed_out_later_is_linked_again(world: Opener) -> None:
    one = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(entry_over_pages), THREE, settings=one) as h:
        before = anchors(h)
        assert before[1] == before[2] == before[3]
        await typed(h, TYPED_FIRST)
        after = anchors(h)
        assert after[1] != before[1] and after[2] == after[3] == after[1]


async def test_an_entry_over_three_batches_is_linked_when_page_3_finishes_before_page_1(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = batches.plan

    def last_first(*args: Any, **kwargs: Any) -> list[Any]:
        from dataclasses import replace

        planned = real(*args, **kwargs)
        return [replace(b, seq=other.seq) for b, other in zip(planned, reversed(planned), strict=True)]

    monkeypatch.setattr(batches, "plan", last_first)
    monkeypatch.setattr(
        wiring, "harness", partial(support.harness, batches=BatchSettings(pages=1, window=1, min_pages=0))
    )
    one = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(entry_over_pages), THREE, settings=one) as h:
        found = anchors(h)
        assert found[1] == found[2] == found[3]


# --- 3: a pause at lane 2 leaves what lane 1 settled --------------------------------------------------


async def test_a_pause_at_lane_2s_sweep_keeps_what_lane_1_said_holds_nothing(
    world: Opener, monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection
) -> None:
    real = lane_extract._Run.store
    cases: list[Any] = []

    async def watched(run: Any, pages_: Any) -> Any:
        cases.append(run.ctx.case_id)
        return await real(run, pages_)

    monkeypatch.setattr(lane_extract._Run, "store", watched)
    model = second.Paused(
        lambda n, r: r.task_id == "T-07s" and n == 2, lambda lane, page: [result_fact(page), _bad_words(page)[0]]
    )
    with pytest.raises(AssertionError, match="paused"):  # the job is left paused, which `world` refuses
        async with world(model, [RESULT]):
            pass
    assert model.calls(1, "T-07s") and model.calls(2, "T-07s")
    found = admin.execute(
        f"select r.reason from app.page_regions r join app.pages p on p.id = r.page_id where {BUNDLE}"  # noqa: S608
        " and r.superseded_at is null",
        (cases[0],),
    ).fetchall()
    assert found and {r for (r,) in found} == {"no_fact"}


# --- 4: regions and the stage row stand or fall together ---------------------------------------------


async def test_a_page_that_could_not_be_written_leaves_no_regions(
    world: Opener, monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection
) -> None:
    real, real_store = repo.store_extraction, lane_extract._Run.store
    left: list[int] = []

    async def broken(conn: Any, case_id: Any, page_id: Any, **kwargs: Any) -> Any:
        if not left:
            raise RuntimeError("made-up failure")
        return await real(conn, case_id, page_id, **kwargs)

    async def watched(run: Any, pages_: Any) -> Any:
        try:
            return await real_store(run, pages_)
        except RuntimeError:
            found = admin.execute(
                f"select count(*) from app.page_regions r join app.pages p on p.id = r.page_id where {BUNDLE}",  # noqa: S608
                (run.ctx.case_id,),
            ).fetchone()
            assert found is not None
            left.append(found[0])
            raise

    monkeypatch.setattr(repo, "store_extraction", broken)
    monkeypatch.setattr(lane_extract._Run, "store", watched)
    async with world(model_of(second.potassium), [RESULT]) as h:
        assert left == [0]
        assert second.live_regions(h)  # written with the page once it is stored


async def test_a_new_reading_closes_open_regions_of_a_page_with_no_stage_row(world: Opener) -> None:
    async with world(model_of(second.potassium), [RESULT]) as h:
        assert second.live_regions(h)
        page_id = fixes.pages(h)[0]["id"]
        h.admin.execute("delete from app.page_stage_results where page_id = %s", (page_id,))
        async with h.worker_db.job(h.case_id) as conn:
            await repo.new_reading(conn, [page_id])
        assert second.live_regions(h) == []


# --- 5: the revision lock comes before any row -------------------------------------------------------


async def test_a_reread_takes_the_revision_lock_before_it_writes(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple[int, str]] = []
    real_lock, real_words, real_settle = page_states.lock_bundle_revisions, repo.store_words, repo.settle_facts

    async def lock(conn: Any) -> None:
        events.append((id(conn), "lock"))
        await real_lock(conn)

    async def store_words(conn: Any, *args: Any, **kwargs: Any) -> None:
        events.append((id(conn), "words"))
        await real_words(conn, *args, **kwargs)

    async def settle(conn: Any, *args: Any) -> None:
        events.append((id(conn), "settle"))
        await real_settle(conn, *args)

    async with world(model_of(second.potassium), [RESULT]) as h:
        monkeypatch.setattr(page_states, "lock_bundle_revisions", lock)
        monkeypatch.setattr(repo, "store_words", store_words)
        monkeypatch.setattr(repo, "settle_facts", settle)
        await typed(h)
    written = [i for i, (_, what) in enumerate(events) if what in ("words", "settle")]
    assert written
    for i in written:
        assert (events[i][0], "lock") in events[:i], "a row was written before the revision lock"


class Recording:
    """A connection that keeps the statements put to it."""

    def __init__(self, conn: Any) -> None:
        self.conn, self.sql = conn, list[str]()

    async def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
        self.sql.append(re.sub(r"\s+", " ", str(sql)))
        return await self.conn.execute(sql, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)


@pytest.mark.parametrize("reset", ["reset_for_reprocess", "reset_unread"])
async def test_a_reset_starts_with_the_revision_lock(world: Opener, reset: str) -> None:
    async with world(model_of(second.potassium), [RESULT]) as h:
        async with h.worker_db.job(h.case_id) as conn:
            recording = Recording(conn)
            await getattr(repo, reset)(recording, h.case_id)
        assert "lock_bundle_revisions" in recording.sql[0]
