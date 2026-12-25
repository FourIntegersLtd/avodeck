"""WRONG-014: the days a question's own wording names, read by code in the pack's date order. Nothing is guessed."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.packs import default_library
from app.features.write.question_dates import days_named
from tests.support.packs import FIXTURE, LAUNCH

TODAY = date(2026, 12, 25)
DAY_FIRST = default_library().combine(*LAUNCH.codes)
MONTH_FIRST = default_library().combine(*FIXTURE.codes)
ONE = date(2021, 5, 17)


@pytest.mark.parametrize(
    ("words", "start", "end"),
    [
        ("Was the review on 17 May 2021 reasonable?", ONE, ONE),
        ("Was the review on the 17th of May 2021 reasonable?", ONE, ONE),
        ("Was the review on May 17, 2021 reasonable?", ONE, ONE),
        ("Was the review (2021-05-17) reasonable?", ONE, ONE),
        ("Was care between 1 March 2019 and 17 May 2021 reasonable?", date(2019, 3, 1), ONE),
        ("Was care in May 2021 reasonable?", date(2021, 5, 1), date(2021, 5, 31)),
        ("Was care from March 2019 to May 2021 reasonable?", date(2019, 3, 1), date(2021, 5, 31)),
        ("Was care between March and May 2021 reasonable?", date(2021, 3, 1), date(2021, 5, 31)),
        ("Was care between November and February 2021 reasonable?", date(2020, 11, 1), date(2021, 2, 28)),
        ("Was care from 3 to 17 May 2021 reasonable?", date(2021, 5, 3), ONE),
        ("Was care from 30 April to 17 May 2021 reasonable?", date(2021, 4, 30), ONE),
        ("Was care between 2015 and 2018 reasonable?", date(2015, 1, 1), date(2018, 12, 31)),
        ("Was care in 2015-2018 reasonable?", date(2015, 1, 1), date(2018, 12, 31)),
        ("Was care between 2015 and May 2021 reasonable?", date(2015, 1, 1), date(2021, 5, 31)),
        ("Was care between 17 May 2021 and 2023 reasonable?", ONE, date(2023, 12, 31)),
        ("The visits of 17 May 2021 and 2 June 2021, and 1 March 2019.", date(2019, 3, 1), date(2021, 6, 2)),
        ("Was care from May 2021 to December 2026 reasonable?", date(2021, 5, 1), TODAY),
    ],
)
def test_the_days_a_question_names_run_from_the_first_to_the_last(words: str, start: date, end: date) -> None:
    assert days_named(words, DAY_FIRST, today=TODAY) == (start, end)


def test_figures_are_read_in_the_packs_own_order() -> None:
    words = "Was the review on 04/05/2021 reasonable?"
    assert days_named(words, DAY_FIRST, today=TODAY) == (date(2021, 5, 4), date(2021, 5, 4))
    assert days_named(words, MONTH_FIRST, today=TODAY) == (date(2021, 4, 5), date(2021, 4, 5))
    assert days_named("On 17/05/2021?", MONTH_FIRST, today=TODAY) is None, "never read in the other order"


def test_a_two_figure_year_is_the_latest_that_has_been() -> None:
    assert days_named("On 17/05/21?", DAY_FIRST, today=TODAY) == (ONE, ONE)
    assert days_named("On 17/05/98?", DAY_FIRST, today=TODAY) == (date(1998, 5, 17), date(1998, 5, 17))


@pytest.mark.parametrize(
    "words",
    [
        "Was the standard met?",
        "Was the 2015 guidance followed?",  # one year alone may be the name of a document
        "See paragraph 3.2.14 of the letter.",
        "Seen once a week 2021 times, and every day 2026.",
        "Will care on 1 January 2030 be reasonable?",
        "Was care on 31 February 2021 reasonable?",
        "He was on 12 tablets and 3 doctors saw him.",
    ],
)
def test_words_that_name_no_day_of_care_give_none(words: str) -> None:
    assert days_named(words, DAY_FIRST, today=TODAY) is None


def test_a_number_beside_a_date_is_not_a_day_of_it() -> None:
    assert days_named("Was it reasonable at 10 on 17 May 2021?", DAY_FIRST, today=TODAY) == (ONE, ONE)
    assert days_named("The doctor may by 17 May 2021 have known.", DAY_FIRST, today=TODAY) == (ONE, ONE)


def test_a_date_of_birth_is_not_a_day_of_care() -> None:
    words = "The patient (DOB 01/02/1950) was seen on 17 May 2021."
    assert days_named(words, DAY_FIRST, today=TODAY) == (ONE, ONE)
    born = "Born 1 February 1950 and seen on 17 May 2021."
    assert days_named(born, DAY_FIRST, today=TODAY, births=[date(1950, 2, 1)]) == (ONE, ONE)
