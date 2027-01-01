"""Cutting a page into rows, lines and clauses (decision 0049 rule 1): pure, no database. Made-up words only."""

from __future__ import annotations

from app.features.pipeline import occurrences
from app.features.pipeline.lane_types import PageWord

SPLITTERS = ("and then", ";")


def box(x: float, y: float, text: str) -> tuple[float, ...]:
    right, bottom = x + 0.08 * len(text), y + 0.12
    return (x, y, right, y, right, bottom, x, bottom)


def line(start: int, y: float, text: str, x: float = 1.0) -> list[PageWord]:
    words = []
    for n, word in enumerate(text.split(), start=start):
        words.append(PageWord(f"w{n}", word, box(x, y, word)))
        x += 0.08 * len(word) + 0.06
    return words


def texts(words: list[PageWord], splitters: tuple[str, ...] = SPLITTERS) -> list[str]:
    on_page = {w.word_id: w.text for w in words}
    return [" ".join(on_page[i] for i in o.word_ids) for o in occurrences.segment(words, splitters)]


def table() -> list[PageWord]:
    """Two rows of two columns, stored column by column."""
    return [
        PageWord("w1", "Alpha", box(1.0, 1.0, "Alpha")),
        PageWord("w2", "Beta", box(1.0, 1.4, "Beta")),
        PageWord("w3", "12", box(4.0, 1.0, "12")),
        PageWord("w4", "34", box(4.0, 1.4, "34")),
    ]


def test_every_word_is_in_exactly_one_occurrence() -> None:
    words = table() + line(5, 3.0, "one two; three and then four") + [PageWord("w11", "loose")]
    found = occurrences.segment(words, SPLITTERS)
    assert sorted(i for o in found for i in o.word_ids) == sorted(w.word_id for w in words)
    assert all(o.occurrence_id == o.word_ids[0] for o in found)


def test_a_table_row_is_one_occurrence_and_a_wrapped_sentence_is_not_joined_by_guesswork() -> None:
    assert texts(table()) == ["Alpha 12", "Beta 34"]
    assert {o.kind for o in occurrences.segment(table(), SPLITTERS)} == {"row"}
    wrapped = line(1, 1.0, "the sentence carries") + line(4, 1.3, "on below")
    assert texts(wrapped) == ["the sentence carries", "on below"]
    assert {o.kind for o in occurrences.segment(wrapped, SPLITTERS)} == {"line"}


def test_a_sentence_with_two_instructions_is_two_occurrences() -> None:
    assert texts(line(1, 1.0, "rest today and then walk tomorrow")) == ["rest today", "and then walk tomorrow"]
    assert texts(line(1, 1.0, "rest today; walk tomorrow")) == ["rest today;", "walk tomorrow"]
    assert texts(line(1, 1.0, "Rest And Then walk")) == ["Rest", "And Then walk"]
    assert texts(line(1, 1.0, "sand thence;x walk")) == ["sand thence;x walk"]
    assert {o.kind for o in occurrences.segment(line(1, 1.0, "a; b"), SPLITTERS)} == {"clause"}


def test_the_same_words_always_give_the_same_anchors() -> None:
    words = table() + line(5, 3.0, "one; two")
    assert occurrences.segment(words, SPLITTERS) == occurrences.segment(list(words), SPLITTERS)


def test_words_without_positions_still_segment() -> None:
    words = [PageWord(f"w{n}", t) for n, t in enumerate("one two; three".split(), start=1)]
    assert texts(words) == ["one two;", "three"]
    assert occurrences.segment([], SPLITTERS) == ()
