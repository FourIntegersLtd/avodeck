"""Third round of review findings on the router (PR #500): a fact the page's answer and the sweep both give is
counted once however their words overlap, and the recorded run counts a fact as the live router does.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

from typing import Any

import pytest

from app.evals import miss_profile
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_second_unit import (
    FIVE,
    GOOD_GLUCOSE,
    SOUND,
    UNKNOWN_GLUCOSE,
    counted,
    detail_of,
    recorded_words,
)

pytestmark = pytest.mark.anyio

LAST_UNIT = (*FIVE[:4], "Glucose 4.1 mmol/L")
WHOLE_GLUCOSE = pointed("result", "p1w9", test="p1w9", value="p1w10", unit="p1w11")
# Glucose with the value printed on the sodium row.
BORROWED_GLUCOSE = pointed("result", "p1w9", test="p1w9", value="p1w4")


async def test_a_fact_that_borrowed_a_value_and_is_put_right_by_the_sweep_is_one_sound_fact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    got, _ = await counted(monkeypatch, words_of(*LAST_UNIT), [*SOUND, BORROWED_GLUCOSE], [WHOLE_GLUCOSE])
    assert got == (5, 0)


async def test_a_fact_that_borrowed_a_value_and_is_still_faulted_by_the_sweep_counts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    half_right = pointed("result", "p1w9", test="p1w9", value="p1w10", date="p1w9")  # the date is no date
    got, _ = await counted(monkeypatch, words_of(*LAST_UNIT), [*SOUND, BORROWED_GLUCOSE], [half_right])
    assert got == (4, 1)


async def test_the_sweep_naming_only_a_leftover_unit_does_not_fault_a_sound_fact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    words = words_of("Potassium 5.9 mmol/L", "Sodium 140 mmol/L", "Chloride 101", "Calcium 2.4")
    starts = (1, 4, 7, 9)
    facts = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}") for n in starts]
    units = [pointed("result", f"p1w{n}", unit=f"p1w{n + 2}", test=f"p1w{n}") for n in starts[:2]]
    got, _ = await counted(monkeypatch, words, facts, units)
    assert got == (4, 0)


@pytest.mark.parametrize("swept", [[GOOD_GLUCOSE, UNKNOWN_GLUCOSE], [UNKNOWN_GLUCOSE, GOOD_GLUCOSE]])
async def test_a_fact_the_sweep_gets_right_stays_sound_beside_an_unusable_answer_about_it(
    monkeypatch: pytest.MonkeyPatch, swept: list[dict[str, Any]]
) -> None:
    got, _ = await counted(monkeypatch, words_of(*FIVE), SOUND, swept)
    assert got == (5, 0)


async def test_two_sound_facts_sharing_a_printed_name_are_two(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9 mmol/L 4.8 mmol/L", "Sodium 140", "Chloride 101", "Calcium 2.4")
    facts = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}") for n in (1, 6, 8, 10)]
    second = pointed("result", "p1w1", value="p1w4", unit="p1w5", test="p1w1")
    got, _ = await counted(monkeypatch, words, facts, [second])
    assert got == (5, 0)


async def test_a_faulted_fact_sharing_only_a_date_with_a_sound_one_is_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    words = words_of("12/03/2021", "Potassium 5.9", "Sodium 140", "Chloride 101", "Glucose 4.1")
    facts = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", date="p1w1") for n in (2, 4, 6)]
    got, _ = await counted(monkeypatch, words, facts, [pointed("result", "p1w8", test="p1w8", date="p1w1")])
    assert got == (3, 1)


# --- the recorded run -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "struck", "expected"),
    [
        ({"test": "Potassium", "value": "5.9"}, (), (1, 0)),
        ({"test": "Potassium", "value": None}, (), (0, 1)),
        ({"test": "Potassium", "value": " "}, (), (0, 1)),
        ({"test": "Potassium", "value": "7.7"}, (), (0, 1)),
        ({"test": "Potassium", "value": "5.9", "unit": "stone"}, (), (0, 1)),
        ({"test": "Potassium", "value": "5.9", "unit": None}, (), (1, 0)),
        ({"test": "Potassium", "value": "5.9", "date": "2021-03-12"}, (), (1, 0)),
        ({"test": "Potassium", "value": "5.9", "date": "2021-03-13"}, (), (0, 1)),
        ({"test": "Potassium", "value": "5.9"}, ("p1w2",), (0, 1)),
    ],
    ids=["whole", "null", "blank", "not-printed", "other-field", "null-unit", "date", "wrong-date", "crossed-out"],
)
def test_the_recorded_run_counts_a_fact_as_the_router_does(
    fields: dict[str, Any], struck: tuple[str, ...], expected: tuple[int, int]
) -> None:
    fact = {"kind": "result", "value": "Potassium 5.9", "word_ids": ["p1w1", "p1w2"], "fields": fields}
    words = recorded_words("Potassium 5.9", "12/03/2021", struck=struck)
    (answer,) = detail_of(words, {"facts": [fact], "entries": []}, [])["answers"]
    assert (answer["sound"], answer["faulted"]) == expected


def test_a_recorded_fact_the_job_dropped_for_one_crossed_out_word_is_still_a_struck_miss() -> None:
    fact = {"kind": "result", "value": "Potassium 5.9", "word_ids": ["p1w1", "p1w2"], "fields": {}}
    detail = detail_of(recorded_words("Potassium 5.9", struck=("p1w2",)), {"facts": [fact], "entries": []}, [])
    run = {"pages": 1, "facts": [], "detail": {"1": detail}}
    wanted = [{"page": 1, "kind": "result", "value": "Potassium 5.9", "quote": "Potassium 5.9"}]
    (miss,) = miss_profile.classify(run, wanted)
    assert miss.cause == miss_profile.STRUCK
