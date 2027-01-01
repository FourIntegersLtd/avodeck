"""Sixth-round review findings on the lane wiring (P1f): the parts that need no database."""

from __future__ import annotations

import pytest

from app.features.pipeline import date_repair, service
from tests.unit.test_pipeline_lane_fifth_unit import claim, texts
from tests.unit.test_pipeline_lane_fourth_unit import MORE, held, new

PAGE = texts("12", "Mar", "2021", "Potassium", "level", "5.9", "mmol")
DATE = ["w1", "w2", "w3"]


def test_a_date_does_not_bridge_the_words_of_a_fact_that_stand_apart() -> None:
    # Citing "level" would leave a value no run of the citation shows: it could be neither checked nor moved.
    assert date_repair.cited_with(["w4", "w6", "w7"], DATE, PAGE, apart=True) == ["w4", "w6", "w7"]


@pytest.mark.parametrize("apart", [True, False])
def test_a_date_still_widens_a_fact_in_one_run(apart: bool) -> None:
    assert date_repair.cited_with(["w6", "w7"], DATE, PAGE, apart=apart) == [w for w, _ in PAGE]


def test_without_words_apart_allowed_the_run_is_as_before() -> None:
    assert date_repair.cited_with(["w4", "w6", "w7"], DATE, PAGE) == [w for w, _ in PAGE]


def test_a_refused_fact_of_this_reading_does_not_swallow_a_fuller_one() -> None:
    refused = held("rejected", {"test": "Potassium"}, {"test": ["w1"]}, ["w1"])
    assert not claim([refused], new(MORE))[0]
    assert claim([refused], new({"test": ("Potassium", "w1")}))[0]


def test_a_refused_fact_does_not_hide_a_checked_one_beside_it() -> None:
    refused = held("rejected", {"test": "Potassium"}, {"test": ["w1"]}, ["w1"])
    checked = held("verified", {n: v for n, (v, _) in MORE.items()}, {n: [w] for n, (_, w) in MORE.items()},
                   ["w1", "w2", "w3"])  # fmt: skip
    assert claim([refused, checked], new(MORE))[0]


def test_a_fact_on_a_page_that_reads_the_same_keeps_its_place() -> None:
    old = texts("Amlodipine", "stopped", "Amlodipine", "started")
    now = texts("Amlodipine", "stopped", "Amlodipine", "started", prefix="n")
    assert service._moved_words(["w3"], "Amlodipine", old, now) == ["n3"]


def test_two_different_marks_after_a_fact_are_kept_in_order() -> None:
    old = texts("60", "-", ")", "next")
    now = texts("was", "60", "-", ")", "next", prefix="n")
    assert service._moved_words(["w1", "w2", "w3"], "60", old, now) == ["n2", "n3", "n4"]
