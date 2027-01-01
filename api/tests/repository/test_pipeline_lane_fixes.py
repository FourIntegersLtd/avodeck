"""Review findings on the lane wiring (work package P1f fixes): facts lost and pages stuck.

Same scripted model as `test_pipeline_lane_wiring`. Names are made up and messages name pages only (rule 6).
"""

from __future__ import annotations

import re
from typing import Any

import psycopg
import pytest

from app.core.ai.ocr import OcrPage, OcrResult
from app.core.contracts.pipeline import extract_page_text
from app.features.pipeline import lane_extract, repo
from app.features.pipeline import wiring as wiring_module
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_lane_wiring import (
    RESULT,
    Opener,
    again,
    model_of,
    result_fact,
    rows,
)
from tests.repository.test_pipeline_reread import sealed_typing
from tests.repository.test_pipeline_support import Harness, facts_of
from tests.support.db import scope_for

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world


class BlankOcr:
    """A page picture with nothing on it."""

    async def analyse(self, document: bytes, model: str = "layout", *, locale: str | None = None) -> OcrResult:
        return OcrResult("layout", (OcrPage(1, 8.3, 11.7, ()),))


@pytest.fixture
def blank_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    real = wiring_module.PipelineServices
    monkeypatch.setattr(wiring_module, "PipelineServices", lambda **kw: real(**{**kw, "ocr": BlankOcr()}))


def typed_pages_in(text: str) -> list[wiring.Page]:
    """`wiring.pages_in`, which also reads the ids of typed words (`e1`)."""
    renamed = re.sub(r"^(> )?e(\d+) ", r"\1p0w\2 ", text, flags=re.MULTILINE)
    found = _pages_in(renamed)
    for page in found:
        page.words = [(w.replace("p0w", "e"), t) for w, t in page.words]
        page.anchor_of = {w.replace("p0w", "e"): a.replace("p0w", "e") for w, a in page.anchor_of.items()}
        page.first = page.first.replace("p0w", "e")
    return found


_pages_in = wiring.pages_in


@pytest.fixture(autouse=True)
def reads_typed_words(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wiring, "pages_in", typed_pages_in)


TYPED = "Surgery note 12 Mar 2021 Potassium 5.9 mmol"


def pages(h: Harness) -> list[dict[str, Any]]:
    return rows(
        h,
        "select p.id, p.bundle_page_no, p.state, a.extracted_at, a.reason from app.pages p"
        " left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        h.case_id,
    )


def stage_rows(h: Harness, stage: str = "extract") -> list[dict[str, Any]]:
    return rows(
        h,
        "select r.* from app.page_stage_results r join app.pages p on p.id = r.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and r.stage = %s",
        h.case_id,
        stage,
    )


async def typed_again(h: Harness) -> None:
    """The expert types out the first page, which reads its words again."""
    page_id = pages(h)[0]["id"]
    h.admin.execute(
        "update app.pages set unreadable = true, transcribed_by_expert_text = %s where id = %s",
        (await sealed_typing(h, page_id, TYPED), page_id),
    )
    async with h.api_db.request(scope_for(h.expert)) as conn:
        await extract_page_text(conn, h.case_id, page_id)
    assert set((await h.drain(timeout=300)).values()) == {"done"}


def suggested(h: Harness) -> list[dict[str, Any]]:
    return [f for f in facts_of(h) if f["status"] == "suggested"]


def potassium_if_there(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
    return [result_fact(page)] if "Potassium" in page.text else []


# --- 1: a new reading of a page ----------------------------------------------------------------------


async def test_a_page_read_again_gets_its_suggestions_back(world: Opener) -> None:
    async with world(model_of(potassium_if_there), [RESULT]) as h:
        assert len(suggested(h)) == 1
        await typed_again(h)
        (fact,) = suggested(h)
        assert fact["fields"]["value"] == "5.9" and fact["word_ids"][0].startswith("e")


async def test_a_page_extracted_again_on_opt_in_gets_its_suggestions_back(world: Opener) -> None:
    async with world(model_of(potassium_if_there), [RESULT]) as h:
        h.admin.execute(
            "insert into app.case_processing (case_id, reprocess_opted_at) values (%s, now())"
            " on conflict (case_id) do update set reprocess_opted_at = now()",
            (h.case_id,),
        )
        async with h.worker_db.job(h.case_id) as conn:
            await h.registry.enqueue(conn, h.case_id, "reprocess_case")
        assert set((await h.drain(timeout=300)).values()) == {"done"}
        assert len(suggested(h)) == 1


@pytest.mark.usefixtures("blank_ocr")
async def test_a_page_first_stored_without_words_is_extracted_once_it_has_some(world: Opener) -> None:
    async with world(model_of(potassium_if_there), [[]]) as h:
        assert suggested(h) == []
        await typed_again(h)
        assert [f["fields"].get("value") for f in suggested(h)] == ["5.9"]


async def test_a_page_that_could_not_be_read_stores_no_extract_result(world: Opener) -> None:
    async with world(model_of(potassium_if_there), [RESULT]) as h:
        page_id = pages(h)[0]["id"]
        h.admin.execute("delete from app.page_stage_results where page_id = %s", (page_id,))
        h.admin.execute("update app.page_analysis set read_failure = 'ocr_failed' where page_id = %s", (page_id,))
        await again(h)
        assert stage_rows(h) == []


async def test_a_page_already_read_at_this_version_is_not_asked_again(world: Opener) -> None:
    model = model_of(potassium_if_there)
    async with world(model, [RESULT]) as h:
        asked = len(model.requests)
        await again(h)
        assert [r.task_id for r in model.requests[asked:] if str(r.task_id).startswith("T-07")] == []
        assert pages(h)[0]["extracted_at"] is not None


# --- 2: facts the machine withdrew -------------------------------------------------------------------


@pytest.mark.parametrize("why,written", [("reread", 1), ("replaced", 1), (None, 0)])
async def test_only_what_the_expert_refused_keeps_a_new_reading_out(
    world: Opener, monkeypatch: pytest.MonkeyPatch, why: str | None, written: int
) -> None:
    async with world(model_of(potassium_if_there), [RESULT]) as h:
        h.admin.execute(
            "update app.facts set status = 'rejected', withdrawn_reason = %s where case_id = %s", (why, h.case_id)
        )
        monkeypatch.setattr(lane_extract, "STAGE_VERSION", lane_extract.STAGE_VERSION + 1)
        await again(h)
        assert len(suggested(h)) == written


# --- 3 and 4: where the page is left -----------------------------------------------------------------


async def test_a_page_that_could_not_be_written_is_marked_failed(
    world: Opener, monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection
) -> None:
    real, real_store = repo.store_extraction, lane_extract._Run.store
    left: list[list[str]] = []

    async def broken(conn: Any, case_id: Any, page_id: Any, **kwargs: Any) -> Any:
        cur = await conn.execute("select bundle_page_no from app.pages where id = %s", (page_id,))
        if (await cur.fetchone())[0] == 2 and not left:
            raise RuntimeError("made-up failure")
        return await real(conn, case_id, page_id, **kwargs)

    async def watched(run: Any, pages_: Any) -> Any:
        try:
            return await real_store(run, pages_)
        except RuntimeError:
            found = admin.execute(
                "select state from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
                " order by bundle_page_no",
                (run.ctx.case_id,),
            ).fetchall()
            left.append([r[0] for r in found])
            raise

    monkeypatch.setattr(repo, "store_extraction", broken)
    monkeypatch.setattr(lane_extract._Run, "store", watched)
    async with world(model_of(potassium_if_there), [RESULT, RESULT]) as h:
        assert left == [["extracted", "failed"]]
        assert [p["state"] for p in pages(h)] == ["extracted", "extracted"]  # the job's next attempt reads it
        assert len(suggested(h)) == 2


@pytest.mark.usefixtures("blank_ocr")
async def test_a_blank_page_ends_extracted(world: Opener) -> None:
    async with world(model_of(potassium_if_there), [[]]) as h:
        assert [p["state"] for p in pages(h)] == ["extracted"]
