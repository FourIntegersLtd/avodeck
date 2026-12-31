"""One core reader for a whole date a person wrote, in the case pack's date order (rule 11)."""

from __future__ import annotations

from datetime import date

import pytest

from app.core import packs
from app.core.dates import read_whole_date
from tests.support.packs import FIXTURE, LAUNCH, Combo


def pack_of(combo: Combo) -> packs.MergedPack:
    return packs.load_library(combo.root).combine(*combo.codes)


@pytest.mark.parametrize(("combo", "written"), [(LAUNCH, "03/04/2020"), (FIXTURE, "04/03/2020")])
def test_numbers_are_read_in_the_packs_date_order(combo: Combo, written: str) -> None:
    assert read_whole_date(written, pack_of(combo)) == date(2020, 4, 3)


@pytest.mark.parametrize("combo", [LAUNCH, FIXTURE])
def test_year_first_and_month_words_read_the_same_everywhere(combo: Combo) -> None:
    for written in ("2020-04-03", " 3 April 2020 "):
        assert read_whole_date(written, pack_of(combo)) == date(2020, 4, 3)


def test_a_date_is_never_guessed() -> None:
    pack = pack_of(LAUNCH)
    # A month that cannot be is not swapped round; part of a date, or a two-figure year, is not a date.
    for written in ("04/23/2020", "April 2020", "03/04/20", "31/02/2020", "", "seen today"):
        assert read_whole_date(written, pack) is None


@pytest.mark.parametrize("combo", [LAUNCH, FIXTURE])
def test_a_year_first_date_with_spaces_is_still_year_month_day(combo: Combo) -> None:
    assert read_whole_date("2020 03 04", pack_of(combo)) == date(2020, 3, 4)


@pytest.mark.parametrize("written", ["0020-03-04", "04/03/0020", "4 March 0020"])
def test_a_year_below_a_thousand_is_not_a_date(written: str) -> None:
    assert read_whole_date(written, pack_of(LAUNCH)) is None


@pytest.mark.parametrize("combo", [LAUNCH, FIXTURE])
@pytest.mark.parametrize("written", ["1961.13.12.", "1961/25/12.", "5/1961/3"])
def test_what_cannot_be_read_is_refused_and_never_guessed(combo: Combo, written: str) -> None:
    """R6-03: a text the shared reader cannot read is not handed to a guessing parser."""
    assert read_whole_date(written, pack_of(combo)) is None


def test_trailing_punctuation_is_trimmed_before_reading() -> None:
    pack = pack_of(LAUNCH)
    for written in ("12.03.1961.", "12 March 1961,", "March 12, 1961.", "1961-03-12;"):
        assert read_whole_date(written, pack) == date(1961, 3, 12)
