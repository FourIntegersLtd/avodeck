"""A-12: two questions that open with the same words still get tabs that can be told apart."""

from __future__ import annotations

from app.features.write.common import short_title, short_titles


def test_questions_with_the_same_opening_are_named_by_where_they_differ() -> None:
    assert short_titles(
        [
            "In your opinion, was the examination on 15 May adequate?",
            "In your opinion, was the referral on 3 June late?",
            "Was the safety advice enough?",
        ]
    ) == ["Examination on 15 May adequate", "Referral on 3 June late", "Was the safety advice enough"]


def test_a_title_no_other_question_shares_is_the_first_clause_as_before() -> None:
    texts = ["Did the assessment, as recorded, meet the standard?", "Was the referral late?"]
    assert short_titles(texts) == [short_title(t) for t in texts]


def test_questions_with_nothing_to_tell_them_apart_get_no_title() -> None:
    assert short_titles(["Was the standard met?", "Was the standard met?"]) == ["", ""]
