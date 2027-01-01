"""Sixth-round review findings on the lane wiring (P1f), through the database. Recorded answers only."""

from __future__ import annotations

from typing import Any

import pytest

from app.features.pipeline import lane_extract
from tests.repository import test_pipeline_lane_fixes as fixes
from tests.repository import test_pipeline_lane_second as second
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_lane_wiring import RESULT, Opener, model_of

pytestmark = pytest.mark.anyio

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world
reads_typed_words = fixes.reads_typed_words
typed = second.typed


async def test_facts_of_words_read_again_meanwhile_are_not_stored(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page was read again after this job opened its words: its answers cite words that are gone. The job that
    read it extracts it."""
    async with world(model_of(second.potassium), [RESULT]) as h:
        kept = lane_extract._Run.store
        written: list[int] = []

        async def read_again_first(self: Any, pages: Any) -> list[int]:
            h.admin.execute("update app.ocr_words set text = text || '\\x00'::bytea where page_id = %s",
                            (pages[0].page_id,))  # fmt: skip
            written.extend(await kept(self, pages))
            return written

        monkeypatch.setattr(lane_extract._Run, "store", read_again_first)
        before = len(fixes.stage_rows(h))
        await typed(h)
        assert written == [] and fixes.suggested(h) == []
        assert len(fixes.stage_rows(h)) == before and fixes.pages(h)[0]["extracted_at"] is None
