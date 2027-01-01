"""Fifth-round review findings on the lane wiring (P1f), through the database. Recorded answers only."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.contracts.pipeline import extract_page_text
from app.features.pipeline import repo
from tests.repository import test_pipeline_lane_fixes as fixes
from tests.repository import test_pipeline_lane_fourth as fourth
from tests.repository import test_pipeline_lane_second as second
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_lane_wiring import RESULT, Opener, lane_env, model_of, rows
from tests.repository.test_pipeline_reread import sealed_typing
from tests.repository.test_pipeline_support import facts_of
from tests.support.db import scope_for

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world
reads_typed_words = fixes.reads_typed_words
typed = second.typed


async def test_a_refused_fact_does_not_swallow_one_with_a_field_added(world: Opener) -> None:
    unit: dict[str, Any] = {}

    def script(lane: int, page: wiring.Page) -> list[dict[str, Any]]:
        return [page.fact("result", test="Potassium", value="5.9", **unit)] if "5.9" in page.text else []

    async with world(model_of(script), [RESULT]) as h:
        await typed(h)
        h.admin.execute("update app.facts set status = 'rejected' where status = 'suggested' and case_id = %s",
                        (h.case_id,))  # fmt: skip
        unit["unit"] = "mmol"
        await typed(h, "Copy of an older surgery note kept here " + second.TYPED)
        assert [f["fields"].get("unit") for f in fixes.suggested(h)] == ["mmol"]


APART = "Surgery note 12 Mar 2021 Potassium level 5.9 mmol"


@pytest.mark.parametrize("again", [APART, "Copy of an older " + APART], ids=["same text", "words moved"])
async def test_an_edited_fact_whose_words_stand_apart_moves_and_stays_one(world: Opener, again: str) -> None:
    async with world(model_of(second.potassium), [RESULT]) as h:
        await typed(h, APART)
        h.admin.execute(
            "update app.facts set status = 'edited', fields = jsonb_set(fields, '{value}', '\"5.8\"')"
            " where status = 'suggested' and case_id = %s",
            (h.case_id,),
        )
        marked = "select f.flagged_for::text as flagged_for from app.fact_flags f where f.case_id = %s order by 1"
        h.admin.execute("delete from app.fact_flags where case_id = %s", (h.case_id,))  # checked, so unmarked
        await typed(h, again)
        now = [f for f in facts_of(h) if f["status"] != "rejected"]
        assert [(f["status"], f["fields"]["value"]) for f in now] == [("edited", "5.8")]
        assert now[0]["field_word_ids"]["value"] == now[0]["word_ids"][1:2]
        shift = len(again.split()) - len(APART.split())
        assert now[0]["word_ids"] == [f"e{n + shift}" for n in (6, 8, 9)]
        assert not rows(h, marked, h.case_id)  # nothing to "Please check": the words are still there


async def test_a_page_whose_previous_page_is_quarantined_gets_its_own_anchor_back(world: Opener) -> None:
    one = lane_env(AI_EXTRACTION_BATCH_SIZE="1")
    async with world(model_of(fourth.entry_over_pages), fourth.THREE, settings=one) as h:
        before = fourth.anchors(h)
        assert before[1] == before[2]
        second_page = fixes.pages(h)[1]["id"]
        h.admin.execute("update app.pages set quarantined = true, quarantine_reason = 'zz' where id = %s",
                        (fixes.pages(h)[0]["id"],))  # fmt: skip
        async with h.api_db.request(scope_for(h.expert)) as conn:
            listed = await repo.linkable_pages(conn, h.case_id)
        assert (second_page, 2, False) in listed
        third = fixes.pages(h)[2]["id"]
        h.admin.execute(
            "update app.pages set unreadable = true, transcribed_by_expert_text = %s where id = %s",
            (await sealed_typing(h, third, "strength 10 mg"), third),
        )
        async with h.api_db.request(scope_for(h.expert)) as conn:
            await extract_page_text(conn, h.case_id, third)
        assert set((await h.drain(timeout=300)).values()) == {"done"}
        after = fourth.anchors(h)
        assert after[2] != after[1] and after[3] == after[2]
