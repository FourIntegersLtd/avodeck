"""Review findings on the lane figures (work package P1f fixes): what is counted, and over which pages."""

from __future__ import annotations

import uuid
from typing import Any

from app.features.pipeline import lane_report


def lane(n: int, groups: list[str], added: int = 0, reasons: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"lane": n, "groups": groups, "added": added, "reasons": list(reasons), "regions_raised": 0,
            "regions_open": 0, "sweep_recovered": 0}  # fmt: skip


def page(*lanes: dict[str, Any], failed: bool = False) -> dict[str, Any]:
    return {"failed": failed, "lanes": list(lanes)}


def test_rates_are_over_the_pages_a_model_lane_read() -> None:
    found = lane_report.summarise([page(lane(1, [])), page(lane(1, ["check_failure"])), page()])
    assert found["pages"] == 3
    assert (found["rates"]["first_pass"], found["rates"]["check_failure"]) == (0.5, 0.5)


def test_a_blind_sample_whose_lane_2_call_failed_is_left_out_of_router_recall() -> None:
    failed = [page(lane(1, ["qa"]), lane(2, ["check_failure"], reasons=(code,))) for code in
              ("provider_error", "schema", "truncated")]  # fmt: skip
    found = lane_report.summarise([*failed, page(lane(1, ["qa"]), lane(2, []))])
    assert found["router"] == {"sampled": 1, "sampled_with_more": 0}


def test_a_page_that_failed_and_then_was_read_is_one_row() -> None:
    page_id = uuid.uuid4()

    def row(stage: str, failed: bool) -> dict[str, Any]:
        return {"page_id": page_id, "stage_version": 1, "stage": stage, "lane": None, "failed": failed,
                "lane_reached": 2}  # fmt: skip

    (only,) = lane_report.from_rows([row("extract_failed", True), row("extract", False)])
    assert only["failed"] is False
