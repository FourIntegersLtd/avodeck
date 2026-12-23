"""`core/contracts/guidance.py` (N-036): one rule for setting guidance apart from the questions asked, so the
consultation screen and the opinion screen split it the same way."""

from __future__ import annotations

from app.core.contracts.guidance import split_by_questions


class _Pack:
    def focus_topics_for(self, text: str) -> list[dict[str, str]]:
        return [{"key": word} for word in ("zzred", "zzblue") if word in text]


ROWS = [{"title": "zzred table"}, {"title": "zzblue table"}, {"title": "zz general"}]


def titles(rows: object) -> list[str]:
    return [row["title"] for row in rows]  # type: ignore[attr-defined]


def test_only_a_row_in_a_subject_no_question_is_in_is_set_apart() -> None:
    matched, other = split_by_questions(ROWS, _Pack(), ["was zzred right?"])

    assert titles(matched) == ["zzred table", "zz general"]
    assert titles(other) == ["zzblue table"]


def test_with_no_question_subject_to_compare_with_everything_stays() -> None:
    for wordings in ([], ["was it right?"]):
        matched, other = split_by_questions(ROWS, _Pack(), wordings)
        assert (len(matched), other) == (3, [])
