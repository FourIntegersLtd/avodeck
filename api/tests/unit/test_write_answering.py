"""N-016: the views and the legal test an opinion is offered come from the pack's entry for the question's kind."""

from __future__ import annotations

from typing import Any

from app.features.write.answering import test_for as legal_test_for
from app.features.write.answering import views_for

VIEWS = [{"code": "yes", "label": "Yes"}, {"code": "no", "label": "No"}]
TEXT = "## First test\n\nWords of the first.\n\n## Second test\n\nWords of the second.\n"


class Pack:
    def __init__(self, *types: dict[str, Any]) -> None:
        self.types = list(types)

    def question_types(self) -> list[dict[str, Any]]:
        return self.types

    def opinion_views(self) -> list[dict[str, str]]:
        return VIEWS

    def legal_tests(self) -> str:
        return TEXT


DECLARED = Pack({"key": "a", "opinion_views": ["no"], "legal_test": "Second test"}, {"key": "b"})


def test_a_kind_is_offered_the_views_and_test_its_entry_names() -> None:
    assert views_for(DECLARED, "a", outside=False) == [VIEWS[1]]
    assert legal_test_for(DECLARED, "a", outside=False) == "## Second test\n\nWords of the second."


def test_a_kind_with_no_entry_is_offered_none() -> None:
    assert views_for(DECLARED, "b", outside=False) == []
    assert legal_test_for(DECLARED, "b", outside=False) == ""


def test_a_question_outside_the_experts_expertise_is_offered_none() -> None:
    assert views_for(DECLARED, "a", outside=True) == []
    assert legal_test_for(DECLARED, "a", outside=True) == ""


def test_a_pack_that_names_none_for_any_kind_offers_its_case_type_views_and_text() -> None:
    plain = Pack({"key": "a"}, {"key": "b"})
    assert views_for(plain, "b", outside=False) == VIEWS
    assert legal_test_for(plain, "b", outside=False) == TEXT
