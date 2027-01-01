"""Fourth round of review findings on the router (PR #500): counting a fact once must not hide a second, faulted
fact, and the recorded run reads a date printed as a month and year.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

from typing import Any

import pytest

from app.features.pipeline import lanes
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_second_unit import counted, detail_of, recorded_words

pytestmark = pytest.mark.anyio

THREE = ("Potassium 5.9 mmol/L", "Sodium 140 mmol/L", "Chloride 101 mmol/L")
SODIUM = pointed("result", "p1w4", test="p1w4", value="p1w5", unit="p1w6")
CHLORIDE = pointed("result", "p1w7", test="p1w7", value="p1w8", unit="p1w9")
# Potassium with the value printed on the sodium row.
BORROWED = pointed("result", "p1w1", test="p1w1", value="p1w5")


@pytest.fixture
def decisions(monkeypatch: pytest.MonkeyPatch) -> list[lanes.Decision]:
    made: list[lanes.Decision] = []
    decide = lanes.decide

    def kept(*args: Any) -> lanes.Decision:
        made.append(decide(*args))
        return made[-1]

    monkeypatch.setattr(lanes, "decide", kept)
    return made


async def test_a_fact_that_borrowed_a_sound_facts_value_is_a_second_faulted_fact(
    monkeypatch: pytest.MonkeyPatch, decisions: list[lanes.Decision]
) -> None:
    got, _ = await counted(monkeypatch, words_of(*THREE), [SODIUM, CHLORIDE], [BORROWED])
    assert got == (2, 1)
    assert "rejected_share" in str(decisions)


async def test_a_sound_fact_does_not_replace_the_faulted_one_that_borrowed_its_value(
    monkeypatch: pytest.MonkeyPatch, decisions: list[lanes.Decision]
) -> None:
    got, _ = await counted(monkeypatch, words_of(*THREE), [BORROWED, CHLORIDE], [SODIUM])
    assert got == (2, 1)
    assert "rejected_share" in str(decisions)


async def test_a_faulted_second_value_of_a_test_is_counted_beside_the_sound_first(
    monkeypatch: pytest.MonkeyPatch, decisions: list[lanes.Decision]
) -> None:
    words = words_of("Potassium 5.9 mmol/L 4.8 mmol/L", "Sodium 140 mmol/L 141 mmol/L")
    first = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", unit=f"p1w{n + 2}") for n in (1, 6)]
    second = [  # the date is no date
        pointed("result", f"p1w{n}", value=f"p1w{n + 3}", unit=f"p1w{n + 4}", test=f"p1w{n}", date=f"p1w{n}")
        for n in (1, 6)
    ]
    got, _ = await counted(monkeypatch, words, first, second)
    assert got == (2, 2)
    assert "rejected_share" in str(decisions)


async def test_two_faulted_values_of_one_test_are_two(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9 mmol/L 4.8 mmol/L", "Sodium 140")
    bad = [pointed("result", "p1w1", value=v, test="p1w1", date="p1w1") for v in ("p1w2", "p1w4")]
    got, _ = await counted(monkeypatch, words, [bad[0]], [bad[1]])
    assert got == (0, 2)


async def test_a_sound_fact_is_not_taken_for_one_whose_name_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    unnamed = pointed("result", "p1w1", value="p1w5", test="p9w999")
    got, _ = await counted(monkeypatch, words_of(*THREE), [SODIUM, CHLORIDE], [unnamed])
    assert got == (2, 1)


@pytest.mark.parametrize(
    ("recorded", "expected"), [("2021-03-01", (1, 0)), ("2021-04-01", (0, 1)), ("2021-03-02", (0, 1))]
)
def test_the_recorded_run_reads_a_date_printed_as_a_month_and_year(recorded: str, expected: tuple[int, int]) -> None:
    fact = {
        "kind": "result",
        "value": "Potassium 5.9",
        "word_ids": ["p1w3", "p1w4"],
        "fields": {"test": "Potassium", "value": "5.9", "date": recorded},
    }
    words = recorded_words("Mar 2021", "Potassium 5.9")
    (answer,) = detail_of(words, {"facts": [fact], "entries": []}, [])["answers"]
    assert (answer["sound"], answer["faulted"]) == expected
