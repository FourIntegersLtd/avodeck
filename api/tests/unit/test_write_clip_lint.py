"""Clips placed in an opinion (decision 0040) and the checks on its words (slice E brief).

A clip is a marker `[[clip:n]]` alone on a line. It is not part of what the expert wrote: the pattern check does not
read it (its number is not a fact), the sentences the checks number leave it out, and so does the draft sent to the
model (`without_clip_lines`). The positions of the sentences in the text stay where they were, so the screen can mark
them.
"""

from __future__ import annotations

from app.features.write.lint_regex import lint, sentence_spans, sentences, without_clip_lines

BODY = "She came in on 15 May 2024 [[cite:1]].\n[[clip:12]]\nThe plan was sensible. Obviously.\n\n[[clip:2]]\n"


def test_a_clip_marker_line_is_not_a_sentence_and_its_number_is_not_a_fact() -> None:
    assert sentences(BODY) == ["She came in on 15 May 2024 [[cite:1]].", "The plan was sensible.", "Obviously."]
    assert [(i.sentence_index, i.type, i.words) for i in lint(BODY, ["obviously"])] == [
        (2, "loaded_language", "Obviously")
    ]


def test_the_checks_are_the_same_with_or_without_the_clip_lines() -> None:
    plain = BODY.replace("[[clip:12]]\n", "").replace("[[clip:2]]\n", "")
    assert [(i.sentence_index, i.type, i.words) for i in lint(BODY, ["obviously"])] == [
        (i.sentence_index, i.type, i.words) for i in lint(plain, ["obviously"])
    ]


def test_sentence_positions_still_point_into_the_saved_text() -> None:
    for (start, end), said in zip(sentence_spans(BODY), sentences(BODY), strict=True):
        assert BODY[start:end] == said


def test_a_sentence_with_no_full_stop_before_a_clip_keeps_its_own_words() -> None:
    body = "Seen on 3 June\n[[clip:1]]\nNext paragraph."
    assert [" ".join(s.split()) for s in sentences(body)] == ["Seen on 3 June Next paragraph."]
    assert [(i.sentence_index, i.words) for i in lint(body, [])] == [(0, "3 June")]


def test_without_clip_lines_drops_only_lines_that_are_a_marker_alone() -> None:
    body = "One.\n  [[clip:1]]  \nTwo [[clip:2]] stays.\n[[cite:1]]\n[[clip:3]]"
    assert without_clip_lines(body) == "One.\nTwo [[clip:2]] stays.\n[[cite:1]]"
    assert without_clip_lines("No figures here.") == "No figures here."


def test_windows_line_endings_make_no_difference_to_what_a_clip_line_is() -> None:
    unix = "She came in on 15 May 2024 [[cite:1]].\n[[clip:12]]\nThe plan was sensible.\n"
    dos = unix.replace("\n", "\r\n")
    assert sentences(dos) and [" ".join(s.split()) for s in sentences(dos)] == [
        " ".join(s.split()) for s in sentences(unix)
    ]
    assert [(i.sentence_index, i.type, i.words) for i in lint(dos, [])] == [
        (i.sentence_index, i.type, i.words) for i in lint(unix, [])
    ]
    assert lint(dos, []) == []  # the 12 is not read as an uncited fact
    for (start, end), said in zip(sentence_spans(dos), sentences(dos), strict=True):
        assert dos[start:end] == said
    assert without_clip_lines("One.\r\n[[clip:1]]\r\nTwo.\r\n") == "One.\nTwo."
