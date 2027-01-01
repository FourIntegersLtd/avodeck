"""Seventh-round review findings on the lane wiring (P1f): the parts that need no database."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.packs import default_library
from app.features.pipeline import lane_extract, repo, service
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_lane_fifth_unit import texts

PAGE = texts("12", "Mar", "2021", "Potassium", "4.9", "5.9", "mmol/L")
LINES = {"w1": 1, "w2": 1, "w3": 1, "w4": 2, "w5": 2, "w6": 2, "w7": 2}
PLACES = {w: [0.1 * n, LINES[w], 0.1 * n + 0.05, LINES[w] + 0.5] for n, (w, _) in enumerate(PAGE, 1)}


def boxed(at: list[float]) -> list[float]:
    left, top, right, bottom = at
    return [left, top, right, top, right, bottom, left, bottom]


def fact(**more: Any) -> repo.NewFact:
    kept = [{"kind": "result", "value": "Potassium 5.9", "word_ids": ["w4", "w6"],
             "fields": {"test": "Potassium", "value": "5.9"}}]  # fmt: skip
    who = SimpleNamespace(dates_of_birth=())
    pack = default_library().combine(*LAUNCH.codes)
    [got] = service._new_facts(
        kept, PAGE, {"w5"}, LINES, {w: boxed(at) for w, at in PLACES.items()}, (1.0, 3.0), pack, who,
        date(2024, 1, 1), **more,
    )  # fmt: skip
    return got


def test_a_date_does_not_bridge_a_crossed_out_word_inside_a_lane_fact() -> None:
    got = fact(from_lanes=True)
    assert got.event_date == date(2021, 3, 12)
    assert got.word_ids == ["w4", "w6"]  # never the crossed-out 4.9


@pytest.mark.anyio
@pytest.mark.parametrize(("then", "now", "same"), [
    ("ocr_failed", None, False), (None, "ocr_failed", False), (None, None, True), ("ocr_failed", "ocr_failed", True),
])  # fmt: skip
async def test_a_page_without_words_is_the_same_reading_only_for_the_same_reason(
    monkeypatch: pytest.MonkeyPatch, then: str | None, now: str | None, same: bool
) -> None:
    async def no_words(conn: object, page_id: object) -> list[repo.StoredWord]:
        return []

    async def reason(conn: object, page_id: object) -> str | None:
        return now

    monkeypatch.setattr(repo, "words_of", no_words)
    monkeypatch.setattr(repo, "read_failure", reason)
    page = SimpleNamespace(page_id="p", loaded=SimpleNamespace(stored=[], read_failure=then))
    assert await lane_extract._Run.still_read_so(cast(Any, None), None, cast(Any, page)) is same
