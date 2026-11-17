"""Clips in the report (decision 0040): the marker `[[clip:n]]` on its own line, and the check that markers and
saved clip refs agree one to one, in first-appearance order. Pure functions: no database."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.contracts import citations, clips
from app.core.contracts.clips import ClipProblem, ClipRef

A = uuid.uuid4()


def refs(n: int) -> list[ClipRef]:
    return [ClipRef(clip_id=uuid.uuid4()) for _ in range(n)]


def codes(body: str, n: int) -> list[tuple[str, int | None]]:
    return [(p.code, p.marker) for p in clips.clip_problems(body, refs(n))]


def test_markers_lists_clip_numbers_in_order_and_ignores_cite_markers() -> None:
    body = "First.\n[[clip:2]]\nThen [[cite:1]] text.\n[[clip:1]]\n[[clip:2]]"
    assert clips.markers(body) == [2, 1, 2]
    assert clips.markers("no markers [[cite:1]] [[clip:]] [[clip:x]]") == []


def test_the_clip_and_cite_markers_do_not_see_each_other() -> None:
    assert citations.markers("[[clip:1]]") == []
    assert clips.markers("[[cite:1]]") == []


def test_a_clip_ref_holds_an_id_and_an_optional_short_caption() -> None:
    assert ClipRef(clip_id=A).caption is None
    assert ClipRef(clip_id=A, caption="Presenting complaint").caption == "Presenting complaint"
    with pytest.raises(ValidationError):
        ClipRef(clip_id=A, caption="x" * 301)
    with pytest.raises(ValidationError):
        ClipRef(clip_id=A, extra="no")  # type: ignore[call-arg]


def test_an_empty_ref_caption_is_left_out_of_the_saved_json() -> None:
    assert ClipRef(clip_id=A).model_dump(mode="json") == {"clip_id": str(A)}
    assert ClipRef(clip_id=A, caption="Drugs").model_dump(mode="json") == {"clip_id": str(A), "caption": "Drugs"}


def test_no_text_and_no_refs_is_clean() -> None:
    assert clips.clip_problems("Just words.\n\nMore words.", []) == []


def test_markers_alone_on_their_lines_in_order_match_their_refs() -> None:
    body = "Intro.\n[[clip:1]]\nMiddle.\n\n  [[clip:2]]  \nEnd."
    assert clips.clip_problems(body, refs(2)) == []
    assert clips.clip_problems("a\r\n[[clip:1]]\r\nb", refs(1)) == []


def test_a_marker_with_no_ref_is_unknown() -> None:
    assert codes("[[clip:1]]\n[[clip:2]]", 1) == [("unknown_marker", 2)]
    assert codes("[[clip:0]]", 1) == [("unknown_marker", 0), ("unused_ref", 1)]


def test_a_ref_with_no_marker_is_unused() -> None:
    assert codes("[[clip:1]]", 3) == [("unused_ref", 2), ("unused_ref", 3)]
    assert codes("Words only.", 1) == [("unused_ref", 1)]


def test_numbers_must_first_appear_as_1_then_2_then_3() -> None:
    assert codes("[[clip:2]]\n[[clip:1]]", 2) == [("numbering", 1)]
    assert codes("[[clip:1]]\n[[clip:3]]\n[[clip:2]]", 3) == [("numbering", 2)]


def test_a_clip_placed_twice_breaks_the_one_to_one_numbering() -> None:
    assert codes("[[clip:1]]\ntext\n[[clip:1]]", 1) == [("numbering", 1)]


def test_a_marker_sharing_its_line_is_not_alone() -> None:
    assert codes("Look at [[clip:1]] here.", 1) == [("not_alone", 1)]
    assert codes("[[clip:1]] and more", 1) == [("not_alone", 1)]
    assert codes("[[clip:1]][[clip:2]]", 2) == [("not_alone", 1), ("not_alone", 2)]
    assert codes("[[clip:1]] [[cite:1]]", 1) == [("not_alone", 1)]


def test_problems_carry_codes_and_numbers_only_never_the_text() -> None:
    body = "Patient says things [[clip:1]] secret words"
    found = clips.clip_problems(body, refs(1))
    assert found == [ClipProblem(code="not_alone", marker=1)]
    assert "secret" not in repr(found)


def test_every_problem_is_reported_in_a_stable_order() -> None:
    body = "x [[clip:2]]\n[[clip:5]]"
    assert codes(body, 3) == [
        ("not_alone", 2),
        ("unknown_marker", 5),
        ("numbering", 2),
        ("unused_ref", 1),
        ("unused_ref", 3),
    ]
