"""FR-08: the marker a draft is stored with changes when what the build writes changes, and only then."""

from __future__ import annotations

import copy

import pytest

from app.core.packs import MergedPack, default_library
from app.features.report import assemble, words
from tests.support.packs import BOTH, Combo


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def pack(request: pytest.FixtureRequest) -> MergedPack:
    combo: Combo = request.param
    return default_library().combine(*combo.codes)


def test_the_same_words_give_the_same_marker(pack: MergedPack) -> None:
    assert assemble.builder_version(pack) == assemble.builder_version(copy.deepcopy(pack))


def test_a_reworded_line_changes_the_marker(pack: MergedPack, monkeypatch: pytest.MonkeyPatch) -> None:
    before = assemble.builder_version(pack)
    monkeypatch.setitem(words._WORDS["en"], "no_tasks", "Said in other words.")
    assert assemble.builder_version(pack) != before


def test_a_change_of_what_is_printed_changes_the_marker(pack: MergedPack, monkeypatch: pytest.MonkeyPatch) -> None:
    before = assemble.builder_version(pack)
    monkeypatch.setattr(assemble, "BUILD_FORMAT", assemble.BUILD_FORMAT + 1)
    assert assemble.builder_version(pack) != before


def test_a_section_the_pack_calls_something_else_changes_the_marker(pack: MergedPack) -> None:
    other = copy.deepcopy(pack)
    before = assemble.builder_version(other)
    section = other._files["report_sections.yaml"]["sections"][0]
    section["label"] = "Called something else"
    assert assemble.builder_version(other) != before


def test_a_corrected_declaration_changes_the_marker(pack: MergedPack, monkeypatch: pytest.MonkeyPatch) -> None:
    before = assemble.builder_version(pack)
    corrected = [{**d, "text": d["text"] + " Corrected."} for d in pack.declarations()]
    monkeypatch.setattr(MergedPack, "declarations", lambda self: corrected)
    assert assemble.builder_version(pack) != before


def test_dates_printed_the_other_way_round_change_the_marker(pack: MergedPack) -> None:
    other = copy.deepcopy(pack)
    before = assemble.builder_version(other)
    other._j["date_order"] = "".join(reversed(other.date_order))
    assert other.date_order != pack.date_order
    assert assemble.builder_version(other) != before
