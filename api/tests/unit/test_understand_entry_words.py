"""U-038, U-075: an entry's words are sent whole, and the pack says which lanes are one row a day in the list."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from app.features.understand import repo, series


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
