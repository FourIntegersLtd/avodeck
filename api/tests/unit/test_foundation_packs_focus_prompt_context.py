"""Prompt context for the focused-review AI tasks T-06b (issues in play) and T-06c (related words): the language and
vocabulary only. They read a letter's issues or one issue's wording, so the record-reading lists (fact kinds, source
types, record hints) are not sent to them. Expected values are read from the pack files (rule 11)."""

from __future__ import annotations

import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH_ROOT, Combo


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


@pytest.mark.parametrize("task", ["T-06b", "T-06c"])
@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_context_is_language_and_vocabulary_only(library: packs.PackLibrary, combo: Combo, task: str) -> None:
    pack = library.combine(*combo.codes)
    context = pack.prompt_context(task)
    assert set(context) == {"language", "vocabulary"}
    assert context["language"] == pack.language
    assert context["vocabulary"] == pack.prompt_context("T-06")["vocabulary"]
