"""The lane follows the page's source as the pipeline classified it (N-009): a hospital entry is not a
practice visit, whatever kind of entry it is."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.packs import default_library
from app.features.understand import lanes
from tests.support.packs import LAUNCH


def _lane_of(kind: str, source: str | None, **fields: Any) -> str:
    pack = default_library().combine(*LAUNCH.codes)
    fact = SimpleNamespace(kind=kind, source=source, fields=fields)
    placed, unplaced = lanes.arrange_for(pack, [fact])
    assert not unplaced
    return next(str(pack.vocabulary["lanes"][key]) for key, got in placed if got)


def _label(key: str) -> str:
    return str(default_library().combine(*LAUNCH.codes).vocabulary["lanes"][key])


@pytest.mark.parametrize("kind", ["consultation", "phone_consultation", "home_visit", "examination", "task"])
def test_an_entry_from_a_hospital_page_is_in_the_hospital_lane(kind: str) -> None:
    assert _lane_of(kind, "hospital") == _label("hospital_and_letters")


@pytest.mark.parametrize(
    ("source", "key"),
    [
        ("primary_care_record", "primary_care_visits"),
        (None, "primary_care_visits"),
        ("out_of_hours", "out_of_hours"),
    ],
)
def test_the_other_sources_land_in_their_own_lane(source: str | None, key: str) -> None:
    assert _lane_of("consultation", source) == _label(key)


def test_a_result_on_a_hospital_page_stays_with_the_results() -> None:
    assert _lane_of("result", "hospital") == _label("results")


def test_a_pack_lane_naming_the_source_wins() -> None:
    table: list[dict[str, Any]] = [
        {"key": "mine", "kinds": ["visit"]},
        {"key": "theirs", "kinds": ["visit"], "when": {"source_type": "elsewhere"}},
    ]
    assert lanes.lane_for("visit", {"source_type": "elsewhere"}, table) == "theirs"


@pytest.mark.parametrize(
    ("source", "own"),
    [("primary_care_record", True), (None, True), ("hospital", False), ("out_of_hours", False)],
)
def test_only_the_specialty_s_own_records_use_its_as_seen_wording(source: str | None, own: bool) -> None:
    assert lanes.is_own_record(default_library().combine(*LAUNCH.codes), source) is own
