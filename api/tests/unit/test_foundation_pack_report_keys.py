"""Report keys the packs carry so that the report screens name nothing themselves (rule 11): the section that
holds each required part, a hint for each section, and the wording of the conflicts section."""

from __future__ import annotations

import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def _sections(pack: packs.MergedPack) -> list[dict[str, object]]:
    return [*pack.report_sections(), *pack.report_appendices()]


@pytest.mark.parametrize("combo", BOTH)
def test_a_required_part_can_name_the_section_that_holds_it(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    named = [item["section"] for item in pack.compliance_checklist()["items"] if "section" in item]

    assert named
    assert set(named) <= {section["key"] for section in _sections(pack)}


def test_the_launch_pack_names_the_five_parts_the_build_can_find(library: packs.PackLibrary) -> None:
    items = library.combine(*LAUNCH.codes).compliance_checklist()["items"]

    assert {item["key"]: item["section"] for item in items if "section" in item} == {
        "qualifications": "cv",
        "instructions": "instructions",
        "range_of_opinion": "range_of_opinion",
        "summary": "summary",
        "duty_and_truth": "declarations",
    }


@pytest.mark.parametrize("combo", BOTH)
def test_every_report_section_carries_a_hint(library: packs.PackLibrary, combo: Combo) -> None:
    for section in _sections(library.combine(*combo.codes)):
        assert str(section.get("hint", "")).strip(), section["key"]


@pytest.mark.parametrize("combo", BOTH)
def test_the_conflicts_section_wording_comes_from_the_pack(library: packs.PackLibrary, combo: Combo) -> None:
    wording = library.combine(*combo.codes).conflicts_wording()

    assert set(wording) == {"heading", "none", "declared"}
    assert all(text.strip() for text in wording.values())


def test_the_two_packs_word_the_conflicts_section_differently(library: packs.PackLibrary) -> None:
    launch, fixture = (library.combine(*combo.codes).conflicts_wording() for combo in BOTH)

    assert launch != fixture
