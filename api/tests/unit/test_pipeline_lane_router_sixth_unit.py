"""Fifth round, continued: the cases of `test_pipeline_lane_router_fifth_unit.py` whose pages or answers never let
the sweep's second fact reach the count, on pages where it does (the leftover words are cited first, so the answer
belongs to the region that holds them).

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

import pytest

from app.features.pipeline import lanes
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_fourth_unit import decisions  # noqa: F401  (fixture)
from tests.unit.test_pipeline_lane_router_second_unit import counted

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("kind", "name", "value", "rows"),
    [
        ("examination", "finding", "value", ("BP 150/90 mmHg 145/88 mmHg", "Pulse 72 bpm 80 bpm")),
        ("prescription", "drug", "dose", ("Amoxicillin 500mg daily 250mg daily", "Ramipril 5mg daily 10mg daily")),
    ],
)
async def test_a_faulted_second_value_the_sweep_finds_is_counted_for_every_kind(
    monkeypatch: pytest.MonkeyPatch,
    decisions: list[lanes.Decision],  # noqa: F811
    kind: str,
    name: str,
    value: str,
    rows: tuple[str, ...],
) -> None:
    first = [pointed(kind, f"p1w{n}", **{name: f"p1w{n}", value: f"p1w{n + 1}"}) for n in (1, 6)]
    second = [pointed(kind, f"p1w{n}", **{value: f"p1w{n + 3}", name: f"p1w{n}", "date": f"p1w{n}"}) for n in (1, 6)]
    got, _ = await counted(monkeypatch, words_of(*rows), first, second)
    assert got == (2, 2)
    assert "rejected_share" in str(decisions)


async def test_a_dose_the_sweep_added_tells_the_next_dose_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Amoxicillin 500mg 250mg", "Ramipril 5mg")
    swept = [
        pointed("prescription", "p1w1", dose="p1w2", drug="p1w1"),
        pointed("prescription", "p1w1", dose="p1w3", drug="p1w1", date="p1w1"),
    ]
    got, _ = await counted(monkeypatch, words, [pointed("prescription", "p1w1", drug="p1w1")], swept)
    assert got == (1, 1)
