"""N-004: a question found in the letter that the expert had already typed is pointed out, never silently added."""

from __future__ import annotations

import pytest

from app.features.setup.letter import same_question

LETTER = "Whether the blood results of 19 February 2024 were acted on appropriately."


@pytest.mark.parametrize(
    ("typed", "typed_ref"),
    [
        ("whether the blood results of 19 february 2024 were acted on appropriately", None),
        ("Were the blood results of 19 February 2024 acted on appropriately?", None),
        ("the blood results of 19 February 2024 were acted on", None),
        ("Blood results question", "4(a)"),
    ],
    ids=["same-words", "reworded", "part-of-it", "same-paragraph"],
)
def test_the_expert_typed_the_letters_question(typed: str, typed_ref: str | None) -> None:
    assert same_question(typed, typed_ref, LETTER, "4(a)")


@pytest.mark.parametrize(
    ("typed", "typed_ref"),
    [
        ("Whether the referral of 3 March 2024 was made in time.", None),
        ("Whether the referral of 3 March 2024 was made in time.", "4(b)"),
        ("results", None),
    ],
    ids=["another", "another-paragraph", "one-word"],
)
def test_a_different_question_is_left_alone(typed: str, typed_ref: str | None) -> None:
    assert not same_question(typed, typed_ref, LETTER, "4(a)")
