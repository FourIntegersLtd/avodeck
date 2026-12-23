"""A question that names a visit's date is found by code (U-075), in the pack's order of day and month."""

from __future__ import annotations

from datetime import date

import pytest

from app.features.understand.named import mentions

ON = date(2024, 5, 1)


@pytest.mark.parametrize(
    "text",
    ["on 1 May 2024?", "1st May 2024", "01 May 2024", "(1 May 2024)", "01/05/2024", "1.5.24", "2024-05-01"],
)
def test_the_date_is_found_however_it_is_written(text: str) -> None:
    assert mentions(text, ON, "dmy")


@pytest.mark.parametrize("text", ["11 May 2024", "May 2024", "21/05/2024", "1 May 2023", "5/1/2024", ""])
def test_another_date_or_part_of_one_is_not(text: str) -> None:
    assert not mentions(text, ON, "dmy")


def test_the_pack_says_which_comes_first() -> None:
    assert mentions("5/1/2024", ON, "mdy")
    assert not mentions("01/05/2024", ON, "mdy")
