"""Seventh round of review findings on the router (PR #500): a faulted second value is counted whatever the sweep's
order, a word two values share does not make them one, and only a made-up word is a fault beside a right fact.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

import pytest

from app.features.pipeline import lanes
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_fourth_unit import decisions  # noqa: F401  (fixture)
from tests.unit.test_pipeline_lane_router_second_unit import counted

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("faulted_first", [True, False])
@pytest.mark.parametrize(
    ("kind", "name", "value", "rows"),
    [
        ("examination", "finding", "value", ("BP 150/90 145/88 mmHg", "Pulse 72 80 bpm")),
        ("prescription", "drug", "dose", ("Amoxicillin 500mg 250mg daily", "Ramipril 5mg 10mg daily")),
        ("referral", "to", "urgency", ("Cardiology urgent routine referral", "Dermatology routine urgent referral")),
    ],
)
async def test_a_faulted_value_of_a_fact_the_page_only_named_is_counted_in_either_order(
    monkeypatch: pytest.MonkeyPatch,
    decisions: list[lanes.Decision],  # noqa: F811
    kind: str,
    name: str,
    value: str,
    rows: tuple[str, ...],
    faulted_first: bool,
) -> None:
    named = [pointed(kind, f"p1w{n}", **{name: f"p1w{n}"}) for n in (1, 5)]
    swept = []
    for n in (1, 5):
        faulted = pointed(kind, f"p1w{n}", **{value: f"p1w{n + 1}", name: f"p1w{n}", "date": f"p1w{n}"})
        sound = pointed(kind, f"p1w{n}", **{value: f"p1w{n + 2}", name: f"p1w{n}"})
        swept += [faulted, sound] if faulted_first else [sound, faulted]
    got, _ = await counted(monkeypatch, words_of(*rows), named, swept)
    assert got == (2, 2)
    assert "rejected_share" in str(decisions)


async def test_two_values_that_share_their_unit_are_two(
    monkeypatch: pytest.MonkeyPatch,
    decisions: list[lanes.Decision],  # noqa: F811
) -> None:
    words = words_of("Ramipril 5 then 10 mg daily", "Amoxicillin 250 then 500 mg daily")
    first = [pointed("prescription", f"p1w{n}", drug=f"p1w{n}", dose=f"p1w{n + 3} p1w{n + 4}") for n in (1, 7)]
    second = [pointed("prescription", f"p1w{n}", dose=f"p1w{n + 1} p1w{n + 4}", drug=f"p1w{n}") for n in (1, 7)]
    got, _ = await counted(monkeypatch, words, first, second)
    assert got == (2, 2)
    assert "rejected_share" in str(decisions)


async def test_a_right_fact_told_again_with_a_made_up_record_is_counted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9 mmol/L", "Sodium 140 mmol/L", "Chloride 101 mmol/L")
    sound = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}", unit=f"p1w{n + 2}") for n in (1, 4)]
    again = {**sound[0], "record_anchor": "p9w999"}
    got, _ = await counted(monkeypatch, words, sound, [again])
    assert got == (2, 0)
