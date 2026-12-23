"""N-016: the views and the legal test an opinion is offered come from the pack's entry for the question's kind."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.core.packs import MergedPack, default_library
from app.features.write.answering import is_answered, views_for
from app.features.write.answering import test_for as legal_test_for
from tests.support.packs import LAUNCH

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


def pack_of(*types: dict[str, Any]) -> MergedPack:
    return cast(MergedPack, Pack(*types))


DECLARED = pack_of({"key": "a", "opinion_views": ["no"], "legal_test": "Second test"}, {"key": "b"})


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
    plain = pack_of({"key": "a"}, {"key": "b"})
    assert views_for(plain, "b", outside=False) == VIEWS
    assert legal_test_for(plain, "b", outside=False) == TEXT


@pytest.mark.parametrize(
    ("body", "view", "views", "answered"),
    [
        ("My words.", "yes", VIEWS, True),
        ("My words.", None, VIEWS, False),  # a view is needed where the kind has views
        ("", "yes", VIEWS, False),  # a view alone is not an answer
        ("  \n", "yes", VIEWS, False),
        ("[[clip:1]]", "yes", VIEWS, False),  # a picture is not words
        ("This is outside my expertise.", None, [], True),
    ],
)
def test_answered_means_words_written_and_a_view_where_one_is_offered(
    body: str, view: str | None, views: list[dict[str, str]], answered: bool
) -> None:
    assert is_answered(body, view, views) is answered


def test_the_shipped_packs_ask_a_causation_question_for_no_breach_view_or_test() -> None:
    pack = default_library().combine(*LAUNCH.codes)
    assert views_for(pack, "causation", outside=False) == []
    assert legal_test_for(pack, "causation", outside=False) == ""
    assert [v["code"] for v in views_for(pack, "breach", outside=False)] == [
        "within_range",
        "at_limit",
        "below_standard",
    ]
    assert legal_test_for(pack, "breach", outside=False).startswith("## Breach of duty")
