"""Lane 0 (decision 0049): only a page that is certainly blank, a cover or a separator goes to no model."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import pytest

from app.features.pipeline import lane_zero
from app.features.pipeline.lane_types import PageWord


@dataclass(frozen=True)
class Rules:
    sweep_terms: Mapping[str, Sequence[str]] = field(
        default_factory=lambda: {"drug": ["zzdrug"], "result_unit": ["zzu"], "alert": ["zz warning"]}
    )
    sweep_not_a_fact: Mapping[str, Sequence[str]] = field(
        default_factory=lambda: {
            "administrative": ["zzcover sheet", "zzconfidential"],
            "furniture": ["zzsection", "zzend of", "zzpage", "warning"],
            "allergy_list": ["zzallergies"],
        }
    )


def words(text: str, **changes: object) -> list[PageWord]:
    return [PageWord(word_id=f"w{n}", text=t, **changes) for n, t in enumerate(text.split())]  # type: ignore[arg-type]


def look(image_blank: bool | None = None) -> lane_zero.PageLook:
    return lane_zero.PageLook(rules=Rules(), image_blank=image_blank)


def test_a_blank_page_is_empty() -> None:
    assert lane_zero.is_empty([], look(image_blank=True))


@pytest.mark.parametrize("image_blank", [False, None])
def test_no_words_is_not_enough_when_the_picture_may_hold_something(image_blank: bool | None) -> None:
    assert not lane_zero.is_empty([], look(image_blank=image_blank))


@pytest.mark.parametrize("text", ["zzsection 3", "ZZEnd of ZZSECTION", "zzcover sheet — zzconfidential", "zzpage 12 ."])
def test_separator_and_cover_pages_are_empty(text: str) -> None:
    assert lane_zero.is_empty(words(text), look())


@pytest.mark.parametrize(
    "text",
    [
        "zzcover sheet 03/04/2024",
        "zzcover sheet 3 April 2024",
        "zzcover sheet 2024",
        "zzsection 140/90",
        "zzsection 5 zzu",
        "zzsection 5zzu",
        "zzsection zzdrug",
        "zzsection zz warning",
        "zzsection unknownword",
        "zzallergies",
        "12",
    ],
)
def test_anything_a_fact_could_rest_on_is_not_empty(text: str) -> None:
    assert not lane_zero.is_empty(words(text), look(image_blank=True))


@pytest.mark.parametrize("changes", [{"confidence": 0.3}, {"handwritten": True}, {"struck": True}])
def test_a_faint_or_handwritten_page_with_few_words_is_not_empty(changes: dict[str, object]) -> None:
    assert not lane_zero.is_empty(words("zzsection 3", **changes), look())


def test_a_page_with_one_result_is_not_empty() -> None:
    assert not lane_zero.is_empty(words("zzsection Hb 112"), look())


@pytest.mark.parametrize(
    "text",
    [
        "zzsection 12 / 03 / 24",
        "zzsection 12 03 98",
        "zzpage 140 / 90",
        "zzsection 7 %",
        "zzconfidential +++",
        "zzconfidential \u2191",
        "zzcover sheet zzconfidential 3 4",
    ],
)
def test_a_date_or_value_split_by_spaces_or_a_lone_sign_is_not_empty(text: str) -> None:
    assert not lane_zero.is_empty(words(text), look(image_blank=True))


def test_a_number_away_from_the_wording_is_not_a_page_number() -> None:
    assert not lane_zero.is_empty(words("zzpage zzdrugless 3"), look())
    assert lane_zero.is_empty(words("zzpage - 3"), look())


def test_ink_the_words_do_not_account_for_keeps_the_page() -> None:
    page = lane_zero.PageLook(rules=Rules(), ink_outside_words=True)
    assert not lane_zero.is_empty(words("zzpage 3"), page)
