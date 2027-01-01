"""Fifth round of review findings on the router (PR #500): one fact told twice is counted once, and a second fact is
told from the first by every field the pack says identifies it, whatever its kind and whatever the sweep's order.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

import pytest

from app.features.pipeline import lanes
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_fourth_unit import decisions  # noqa: F401  (fixture)
from tests.unit.test_pipeline_lane_router_second_unit import counted

pytestmark = pytest.mark.anyio


async def test_a_sound_fact_told_again_with_its_unit_is_counted_once(
    monkeypatch: pytest.MonkeyPatch,
    decisions: list[lanes.Decision],  # noqa: F811
) -> None:
    rows = ("Potassium 5.9 H mmol/L", "Sodium 140 L mmol/L", "Chloride 101 H mmol/L", "Urea 7 mmol/L")
    first = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", flag=f"p1w{n + 2}") for n in (1, 5, 9)]
    bad = pointed("result", "p1w13", test="p1w13", value="p1w14", unit="p1w15", date="p1w13")
    again = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", unit=f"p1w{n + 3}") for n in (1, 5, 9)]
    got, _ = await counted(monkeypatch, words_of(*rows), [*first, bad], again)
    assert got == (3, 1)
    assert "rejected_share" in str(decisions)


@pytest.mark.parametrize(
    ("kind", "name", "value", "rows"),
    [
        ("examination", "finding", "value", ("BP 150/90 145/88", "Pulse 72 80")),
        ("prescription", "drug", "dose", ("Amoxicillin 500mg 250mg", "Ramipril 5mg 10mg")),
    ],
)
async def test_a_faulted_second_value_is_counted_when_the_value_is_not_mandatory(
    monkeypatch: pytest.MonkeyPatch,
    decisions: list[lanes.Decision],  # noqa: F811
    kind: str,
    name: str,
    value: str,
    rows: tuple[str, ...],
) -> None:
    first = [pointed(kind, f"p1w{n}", **{name: f"p1w{n}", value: f"p1w{n + 1}"}) for n in (1, 4)]
    second = [pointed(kind, f"p1w{n}", **{name: f"p1w{n}", value: f"p1w{n + 2}", "date": f"p1w{n}"}) for n in (1, 4)]
    got, _ = await counted(monkeypatch, words_of(*rows), first, second)
    assert got == (2, 2)
    assert "rejected_share" in str(decisions)


async def test_two_facts_of_one_record_that_share_no_word_are_two(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Missed 12/03/2021 clinic 14/04/2021 nurse")
    first = pointed("missed_appointment", "p1w1", date="p1w2", appointment_type="p1w3")
    second = pointed("missed_appointment", "p1w1", date="p1w5", appointment_type="p1w5")
    got, _ = await counted(monkeypatch, words, [first], [second])
    assert got == (1, 1)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_the_count_does_not_depend_on_the_sweeps_order(
    monkeypatch: pytest.MonkeyPatch, order: tuple[int, int]
) -> None:
    words = words_of("Potassium 5.9 mmol/L 4.8 mmol/L", "Sodium 140")
    held = pointed("result", "p1w1", test="p1w1", value="p1w2", date="p1w1")
    swept = [pointed("result", "p1w1", test="p1w1"), pointed("result", "p1w1", test="p1w1", value="p1w4", date="p1w1")]
    got, _ = await counted(monkeypatch, words, [held], [swept[i] for i in order])
    assert got == (0, 2)


async def test_a_value_the_page_does_not_have_is_a_fault_beside_the_sound_fact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    words = words_of("Potassium 5.9 mmol/L", "Sodium 140 mmol/L", "Chloride 101 mmol/L")
    sound = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", unit=f"p1w{n + 2}") for n in (1, 4)]
    invented = pointed("result", "p1w1", test="p1w1", value="p9w999")
    got, _ = await counted(monkeypatch, words, sound, [invented])
    assert got == (2, 1)


async def test_a_value_a_merged_fact_added_still_tells_the_next_one_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Amoxicillin 500mg 250mg", "Ramipril 5mg")
    held = pointed("prescription", "p1w1", drug="p1w1")
    swept = [
        pointed("prescription", "p1w1", drug="p1w1", dose="p1w2"),
        pointed("prescription", "p1w1", drug="p1w1", dose="p1w3", date="p1w1"),
    ]
    got, _ = await counted(monkeypatch, words, [held], swept)
    assert got == (1, 1)
