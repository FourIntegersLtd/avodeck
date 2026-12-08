"""A section's plain-words label comes from the per-language words table, like every other word Avodeck writes."""

from __future__ import annotations

import pytest

from app.features.report import words


def test_the_review_scope_heading_is_looked_up_in_the_words_table_for_the_pack_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(words._WORDS, "xx", {"section_review_scope": "Heading in xx"})
    assert words.section_label("review_scope", "xx") == "Heading in xx"
    assert words.section_label("review_scope", "xx-YY") == "Heading in xx"


def test_the_heading_falls_back_to_english_for_a_language_with_no_words_and_other_keys_to_plain_words() -> None:
    assert words.section_label("review_scope", "zz") == "What I reviewed"
    assert words.section_label("review_scope", "en-GB") == "What I reviewed"
    assert words.section_label("some_section", "en") == "Some section"
