"""U-038, U-075: an entry's words are sent whole, and the pack says which lanes are one row a day in the list."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest

from app.features.understand import named, repo, series


class Pack:
    def lanes(self) -> list[dict[str, Any]]:
        return [{"key": "one", "series": {"kinds": ["a"], "same": ["name"]}}, {"key": "two"}]


def test_an_entry_keeps_all_its_words() -> None:
    words = " ".join(["word"] * 60)
    fact = repo.SeenFact(uuid.uuid4(), uuid.uuid4(), 1, "a", {}, words, date(2024, 1, 1), None, "verified", 1)
    assert repo.summary_of(fact) == words


def test_only_a_lane_with_a_series_rule_is_one_row_a_day() -> None:
    assert series.by_day(Pack(), "one") is True  # type: ignore[arg-type]
    assert series.by_day(Pack(), "two") is False  # type: ignore[arg-type]


@pytest.mark.parametrize("words", ["1/7/9% 02:10", "31/02/2021", "3.4.202", "1/7/21 25:10"])
def test_a_date_that_does_not_read_is_misread(words: str) -> None:
    assert named.misread_date(words, "DMY") is True


@pytest.mark.parametrize("words", [None, "", "03/04/2021", "3-4-21 02:10", "2021-04-03", "Seen on 1/7/9%", "128/82"])
def test_other_words_are_not(words: str | None) -> None:
    assert named.misread_date(words, "DMY") is False


def test_day_and_month_are_read_in_the_packs_order() -> None:
    assert named.misread_date("12/31/2021", "MDY") is False
    assert named.misread_date("12/31/2021", "DMY") is True
