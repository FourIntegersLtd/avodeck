"""Pack text an expert reads on screen or sends (U-009, U-011, U-024, U-048, U-063, U-075)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.core import packs

from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo
from tests.unit.test_foundation_pack_pipeline_settings import SLOTS

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def test_the_legal_tests_carry_no_build_note(library: packs.PackLibrary) -> None:
    text = library.combine(*LAUNCH.codes).legal_tests()
    assert "screen" not in text.lower()


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_final_check_titles_are_plain_words(library: packs.PackLibrary, combo: Combo) -> None:
    for check in library.combine(*combo.codes).final_checks():
        assert not re.search(r"\.(md|ya?ml)\b|_", check["text"]), check["key"]


def test_every_core_check_has_a_name_on_screen() -> None:
    source = (REPO / "api/app/features/report/checks.py").read_text()
    core = re.findall(r'"([a-z_]+)"', source.split("\nCORE = (", 1)[1].split("\n)", 1)[0])
    named = set(json.loads((REPO / "web/src/foundation/i18n/en-GB.json").read_text()))
    words = (REPO / "web/src/capabilities/report/words.ts").read_text()
    named |= {f"report.{key}" for key in re.findall(r'"(check\.name\.[a-z_]+)"', words)}
    assert core, "no core checks found"
    assert not [key for key in core if f"report.check.name.{key}" not in named]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_request_greets_a_named_person_when_the_caller_has_one(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    named = pack.instructing_party_request(**SLOTS, greeting="Zz Named Person")
    assert "Zz Named Person," in named["body"]
    unnamed = pack.instructing_party_request(**SLOTS)
    assert f"{pack.instructing_party_types()[0]['label']}," in unnamed["body"]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_page_in_the_request_is_written_as_a_page(library: packs.PackLibrary, combo: Combo) -> None:
    words = library.combine(*combo.codes).page_reference(819)
    assert "819" in words and words != "819"


def test_the_loaded_word_list_covers_more_than_a_handful(library: packs.PackLibrary) -> None:
    words = library.combine(*LAUNCH.codes).loaded_language()
    assert {"clearly", "negligent", "shocking", "reckless"} <= set(words)


def test_results_group_into_series_by_test_and_day(library: packs.PackLibrary) -> None:
    lane = next(lane for lane in library.combine(*LAUNCH.codes).lanes() if lane["key"] == "results")
    assert lane["series"] == {"kinds": ["result"], "same": ["test"], "max_gap_days": 0, "min_count": 2}
