"""WRONG-014: the days a question's own wording names, read by code in the pack's date order. Nothing is guessed."""

from __future__ import annotations

import copy
import time
from datetime import date

import pytest

from app.core.packs import MergedPack, default_library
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


@pytest.mark.parametrize(
    ("words", "start", "end"),
    [
        ("Was care since March 2015 reasonable?", date(2015, 3, 1), TODAY),
        ("Was care since at least March 2015 reasonable?", date(2015, 3, 1), TODAY),
        ("Was care from March 2015 onwards reasonable?", date(2015, 3, 1), TODAY),
        ("Was care from 3 May 2015 to date reasonable?", date(2015, 5, 3), TODAY),
        ("Was care from 2015 to date reasonable?", date(2015, 1, 1), TODAY),
        ("Was care since March 2015 until May 2016 reasonable?", date(2015, 3, 1), date(2016, 5, 31)),
        ("Was care in 2019 reasonable?", date(2019, 1, 1), date(2019, 12, 31)),
        ("Was care during early 2020 reasonable?", date(2020, 1, 1), date(2020, 12, 31)),
        ("Was care in 2019/20 reasonable?", date(2019, 1, 1), date(2020, 12, 31)),
        ("Was care in 05/2021 reasonable?", date(2021, 5, 1), date(2021, 5, 31)),
        ("Was care from 03/2021 to 05/2021 reasonable?", date(2021, 3, 1), date(2021, 5, 31)),
        ("Was the review on 17 May 21 reasonable?", ONE, ONE),
        ("Was care 17/05/21-20/05/21 reasonable?", ONE, date(2021, 5, 20)),
        ("The visits of 15, 16 and 17 May 2021.", date(2021, 5, 15), ONE),
        ("The visits of 3 March, 6 April and 17 May 2021.", date(2021, 3, 3), ONE),
        ("The care in March, April and May 2021.", date(2021, 3, 1), date(2021, 5, 31)),
        ("Was care between 15/05 and 17/05/2021 reasonable?", date(2021, 5, 15), ONE),
    ],
)
def test_open_periods_years_and_lists_are_read_whole(words: str, start: date, end: date) -> None:
    assert days_named(words, DAY_FIRST, today=TODAY) == (start, end)


@pytest.mark.parametrize(
    ("words", "wanted"),
    [
        ("Was the advice given between 1900 and 2000 on 17 May 2021 reasonable?", (ONE, ONE)),
        ("Was the advice given between 2000 and 2030 hours on 17 May 2021 reasonable?", (ONE, ONE)),
        ("Was it right to give 2000 to 2010 ml?", None),
        ("Was a call between 2000 and 2015 hrs reasonable?", None),
    ],
)
def test_clock_times_and_amounts_are_not_years(words: str, wanted: tuple[date, date] | None) -> None:
    assert days_named(words, DAY_FIRST, today=TODAY) == wanted


@pytest.mark.parametrize(
    "born",
    [
        "The patient (DOB 01/02/1950)",
        "The patient, born 1 February 1950,",
        "The patient, born in 1950,",
        "The patient, whose date of birth is 1 February 1950,",
        "The patient (date of birth: February 1950)",
    ],
)
def test_a_date_of_birth_is_not_a_day_of_care(born: str) -> None:
    """Read from the words alone, so everyone who opens the question gets the same answer."""
    assert days_named(f"{born} was seen on 17 May 2021.", DAY_FIRST, today=TODAY) == (ONE, ONE)
    assert days_named(f"{born} was seen once.", DAY_FIRST, today=TODAY) is None


@pytest.mark.parametrize(
    "words",
    [
        "Please see my letter dated 5 November 2025.",
        "Please see the letter of 5 November 2025.",
        "In light of the instructions dated the 5th of November 2025, please answer.",
        "The report of 05/11/2025 refers.",
    ],
)
def test_the_date_of_a_document_is_not_a_day_of_care(words: str) -> None:
    assert days_named(f"{words} Was the examination reasonable?", DAY_FIRST, today=TODAY) is None
    assert days_named(f"{words} Was care on 17 May 2021 reasonable?", DAY_FIRST, today=TODAY) == (ONE, ONE)


def test_a_long_run_of_spaces_is_not_slow() -> None:
    began = time.perf_counter()
    assert days_named(f"On 17{' ' * 2900}May 2021?", DAY_FIRST, today=TODAY) == (ONE, ONE)
    assert time.perf_counter() - began < 2


def joined_with(words: list[str] | None) -> MergedPack:
    """The case's pack with these words for joining two dates, or with none given."""
    pack = copy.deepcopy(DAY_FIRST)
    pack.vocabulary.pop("period_joining_words", None)
    if words:
        pack.vocabulary["period_joining_words"] = words
    return pack


def test_the_words_that_join_two_dates_come_from_the_pack() -> None:
    other = joined_with(["bis"])
    assert days_named("Care 3 bis 17 May 2021?", other, today=TODAY) == (date(2021, 5, 3), ONE)
    assert days_named("Care in 2015 bis 2018?", other, today=TODAY) == (date(2015, 1, 1), date(2018, 12, 31))
    assert days_named("Care from 3 to 17 May 2021?", other, today=TODAY) == (ONE, ONE)


def test_with_no_joining_words_in_the_pack_only_a_dash_joins_dates() -> None:
    none = joined_with(None)
    assert days_named("Care from 3 to 17 May 2021?", none, today=TODAY) == (ONE, ONE)
    assert days_named("Care 3-17 May 2021?", none, today=TODAY) == (date(2021, 5, 3), ONE)


@pytest.mark.parametrize("pack", [DAY_FIRST, MONTH_FIRST], ids=["launch", "fixture"])
def test_every_pack_says_which_words_join_two_dates(pack: MergedPack) -> None:
    assert "and" in pack.vocabulary.get("period_joining_words", [])


@pytest.mark.parametrize("pack", [DAY_FIRST, MONTH_FIRST], ids=["launch", "fixture"])
@pytest.mark.parametrize("task", ["T-02", "T-04", "T-06", "T-06b", "T-06c", "T-07d"])
def test_the_joining_words_are_read_by_code_and_never_sent_to_a_model(pack: MergedPack, task: str) -> None:
    assert "period_joining_words" not in pack.prompt_context(task)["vocabulary"]
