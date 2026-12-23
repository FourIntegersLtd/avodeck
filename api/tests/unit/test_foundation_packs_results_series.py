"""The results lane draws the same test on the same day as one bar (U-075): a series whose pause is no days at all
is a valid rule. Read from the packs (rule 11)."""

from __future__ import annotations

from app.core.packs import default_library
from tests.support.packs import LAUNCH


def test_the_launch_results_lane_groups_the_same_test_of_one_day() -> None:
    lane = next(lane for lane in default_library().combine(*LAUNCH.codes).lanes() if lane["key"] == "results")
    assert lane["series"] == {"kinds": ["result"], "same": ["test"], "max_gap_days": 0, "min_count": 2}
