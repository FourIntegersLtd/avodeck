"""Prompt context for the focused-review AI tasks T-06b (issues in play) and T-06c (related words): the language and
vocabulary only (T-06c also gets the specialty's `search_words`, the wording of what an issue is looked for by).
They read a letter's issues or one issue's wording, so the record-reading lists (fact kinds, source types, record
hints) are not sent to them. Expected values are read from the pack files (rule 11)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT, Combo, copy_packs


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_issues_context_is_language_and_vocabulary_only(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    context = pack.prompt_context("T-06b")
    assert set(context) == {"language", "vocabulary"}
    assert context["language"] == pack.language
    assert context["vocabulary"] == pack.prompt_context("T-06")["vocabulary"]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_related_words_context_adds_the_packs_search_word_wording(library: packs.PackLibrary, combo: Combo) -> None:
    """T-06c's template names no kind of record or word (rule 11): the specialty's `search_words` says what the
    records are and which kinds of word an issue is looked for by."""
    pack = library.combine(*combo.codes)
    context = pack.prompt_context("T-06c")
    assert set(context) == {"language", "vocabulary", "search_words"}
    assert context["language"] == pack.language
    assert context["vocabulary"] == pack.prompt_context("T-06")["vocabulary"]
    written = combo.raw("specialty", "focus_topics.yaml")["search_words"]
    assert context["search_words"] == {"records": written["records"], "kinds": written["kinds"]}


def test_the_search_word_wording_differs_between_the_launch_and_fixture_packs(library: packs.PackLibrary) -> None:
    launch, fixture = (library.combine(*c.codes).prompt_context("T-06c")["search_words"] for c in BOTH)
    assert launch["records"] != fixture["records"] and launch["kinds"] != fixture["kinds"]


def test_a_pack_that_gives_no_search_words_still_loads(tmp_path: Path) -> None:
    """The file's `search_words` is optional: the template then gets a neutral 'the records' and no kinds."""
    launch, fixture = copy_packs(tmp_path)
    path = fixture / "specialty" / "zz-specialty" / "focus_topics.yaml"
    path.write_text(re.sub(r"(?ms)^search_words:.*?(?=^\S|\Z)", "", path.read_text()))
    pack = packs.load_library(launch, fixture).combine(*FIXTURE.codes)
    assert pack.prompt_context("T-06c")["search_words"] == {"records": "the records", "kinds": ""}


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_screen_word_for_the_court_number_is_not_sent_to_a_model(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    for task in ("T-02", "T-04", "T-06", "T-06b"):
        assert "court_number" not in pack.prompt_context(task)["vocabulary"]
