"""Prompt context for T-07d (the AI read of focused review): the wording, what the records are, and the closed list of
reasons. Read from the pack files (rule 11); the record-reading lists of T-07b are not sent."""

from __future__ import annotations

import pytest

from app.core.packs import default_library
from tests.support.packs import BOTH, Combo


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_context_is_the_wording_and_the_packs_closed_reasons(combo: Combo) -> None:
    pack = default_library().combine(*combo.codes)
    context = pack.prompt_context("T-07d")
    assert set(context) == {"language", "vocabulary", "search_words", "reasons"}
    assert context["search_words"] == pack.focus_search_words()
    written = combo.raw("specialty", "focus_topics.yaml")["raise_reasons"]
    assert context["reasons"] == [r["key"] for r in written]
