"""ADR 0049: a page whose first lane found no fact and answered "no fact" to every region passes on the lane's own
word, so the paid run counts such pages separately. All numbers are made up.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.evals import lanes_report


def first(**changed: Any) -> dict[str, Any]:
    return {
        "lane": 1, "action": "accept", "reasons": [], "groups": [], "facts": 0, "added": 0, "regions_raised": 2,
        "regions_open": 0, "sweep_recovered": 0, "sweep_answer_ids": [], "flagged": [], **changed,
    }  # fmt: skip


def figures_of(*lanes: dict[str, Any], expected_on: tuple[int, ...] = (), failed: tuple[int, ...] = ()) -> Any:
    reports = [{"page": n, "failed": n in failed, "lane_reached": 1, "lanes": [one]} for n, one in enumerate(lanes, 1)]
    state = {"pages": {str(r["page"]): {"words": []} for r in reports}, "reports": reports, "facts": []}
    facts = [{"page": n, "kind": "result", "value": "Zzkalium 99", "fields": {}} for n in expected_on]
    found = lanes_report.figures(state, [], {"pages": [], "facts": facts})
    return {f["name"]: (f["part"], f["whole"]) for f in found}


def test_pages_passed_on_the_lanes_own_word_are_counted_with_those_that_hold_an_expected_fact() -> None:
    found = figures_of(first(), first(), first(facts=3, added=3), first(regions_open=1), expected_on=(2, 3))
    assert found["router.own_word"] == (2, 4)
    assert found["router.own_word.with_expected_fact"] == (1, 2)


def test_a_page_with_no_region_raised_is_counted_apart() -> None:
    found = figures_of(first(), first(regions_raised=0), first(regions_raised=0), expected_on=(2,))
    assert found["router.own_word"] == (1, 3)
    assert found["router.no_fact_no_region"] == (2, 3)
    assert found["router.no_fact_no_region.with_expected_fact"] == (1, 2)


@pytest.mark.parametrize("why", ["provider_error", "schema", "truncated", "refused", "coverage"])
def test_a_page_that_passed_no_check_is_not_on_the_lanes_own_word(why: str) -> None:
    found = figures_of(first(), first(reasons=[why]), first(reasons=[why], regions_raised=0))
    assert found["router.own_word"] == (1, 3)
    assert found["router.no_fact_no_region"] == (0, 3)


def test_a_failed_page_is_not_counted() -> None:
    assert figures_of(first(), first(), failed=(2,))["router.own_word"] == (1, 1)


def test_pages_a_second_lane_read_anyway_are_shown_apart() -> None:
    found = figures_of(first(), first(groups=["risk"], action="escalate"), first(groups=["qa"], action="escalate"))
    assert found["router.own_word"] == (3, 3)
    assert found["router.own_word.read_again"] == (2, 3)
