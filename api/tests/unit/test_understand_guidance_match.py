"""N-036: guidance in force is split into what matches the questions and the rest; nothing is dropped."""

from __future__ import annotations

from typing import Any

from app.core.packs import match_focus_topics
from app.features.understand import guidelines

TOPICS = [{"key": "alpha", "triggers": ["alpha"]}, {"key": "beta", "triggers": ["beta"]}]
ALPHA = {"code": "G1", "title": "Alpha: what to do"}
BETA = {"code": "G2", "title": "Beta: what to do"}
UNTOPICED = {"code": "G3", "title": "General advice"}


class Pack:
    def focus_topics_for(self, text: str) -> list[dict[str, Any]]:
        return match_focus_topics(TOPICS, text)


def codes(rows: list[Any]) -> list[str]:
    return [str(r["code"]) for r in rows]


def test_guidance_on_another_subject_is_set_apart() -> None:
    matched, other = guidelines.split_by_questions(
        [ALPHA, BETA, UNTOPICED], Pack(), ["Was the care for the alpha complaint acceptable?"]
    )
    assert codes(matched) == ["G1", "G3"]
    assert codes(other) == ["G2"]


def test_with_no_question_wording_nothing_is_set_apart() -> None:
    matched, other = guidelines.split_by_questions([ALPHA, BETA], Pack(), [])
    assert codes(matched) == ["G1", "G2"]
    assert other == []


def test_when_no_question_is_in_any_topic_nothing_is_set_apart() -> None:
    matched, other = guidelines.split_by_questions([ALPHA, BETA], Pack(), ["Was the care acceptable?"])
    assert codes(matched) == ["G1", "G2"]
    assert other == []
