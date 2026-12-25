"""BLOCKS-004: a fact's date is stored only when it is printed where the fact is (F12).

The model's own writing of a date was turned into one without looking at the page, and a date anywhere on the page
would do. The words are made up."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.packs import MergedPack, default_library
from app.features.pipeline import date_repair, dates
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_entries import laid_out

ANCHOR = dt.date(2026, 1, 10)
KIND = "result"
CARD = ["12.5.86 TSH 8.9", "19.9.86 TSH 4.1", "seen again", "26.10.87 TSH 3.3"]


@pytest.fixture
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


def date_of(pack: MergedPack, page: list[str], cited: str, pointed: str | None) -> date_repair.Dated:
    """The date of the fact citing `cited` (the first run of words that reads so)."""
    ordered, lines = laid_out(page)
    texts, want = [t for _, t in ordered], cited.split()
    at = next(i for i in range(len(texts)) if texts[i : i + len(want)] == want)
    field = dates.date_field(pack, KIND)
    assert field is not None
    ids = [w for w, _ in ordered[at : at + len(want)]]
    got = date_repair.date_a_fact(KIND, {field: pointed}, ids, ordered, set(), lines, pack, anchor=ANCHOR)
    text = dict(ordered)
    if got.when is not None:
        assert got.date_word_ids, "a date keeps the words that print it"
        read = dates.find([(w, text[w]) for w in got.date_word_ids], pack)
        assert [(d.value.day, d.value.month) for d in read] == [(got.when.day, got.when.month)]
    return got


@pytest.mark.parametrize(
    ("cited", "wrong"),
    [("TSH 8.9", "12.6.88"), ("TSH 4.1", "19.9.88"), ("TSH 3.3", "21.10.87"), ("12.5.86 TSH 8.9", "12.6.88")],
)
def test_the_models_own_writing_of_a_date_is_never_stored(pack: MergedPack, cited: str, wrong: str) -> None:
    got = date_of(pack, CARD, cited, wrong)
    assert (got.when, got.basis) == (None, dates.PLEASE_CHECK)


@pytest.mark.parametrize(
    ("cited", "printed", "when"),
    [
        ("TSH 8.9", "12.5.86", dt.date(1986, 5, 12)),
        ("19.9.86 TSH 4.1", "19.9.86", dt.date(1986, 9, 19)),
        ("seen again", "19.9.86", dt.date(1986, 9, 19)),
        ("TSH 3.3", "26.10.87", dt.date(1987, 10, 26)),
    ],
)
def test_a_date_copied_from_the_facts_own_line_or_entry_is_read(
    pack: MergedPack, cited: str, printed: str, when: dt.date
) -> None:
    got = date_of(pack, CARD, cited, printed)
    assert (got.when, got.basis) == (when, dates.PRINTED_CENTURY)


def test_another_lines_date_is_refused_even_though_it_is_on_the_page(pack: MergedPack) -> None:
    for cited, other in (("TSH 4.1", "12.5.86"), ("TSH 8.9", "26.10.87"), ("seen again", "12.5.86")):
        assert date_of(pack, CARD, cited, other).basis == dates.PLEASE_CHECK


def test_a_date_below_the_fact_is_refused(pack: MergedPack) -> None:
    page = ["TSH 4.1", "nothing else", "Printed 04/11/2024"]
    assert date_of(pack, page, "TSH 4.1", "04/11/2024").basis == dates.PLEASE_CHECK


def test_a_date_in_the_heading_well_above_a_table_is_read(pack: MergedPack) -> None:
    page = ["Collected 03/02/2024 Reported 05/02/2024", "Test Result", "TSH 4.1", "Sodium 140"]
    got = date_of(pack, page, "Sodium 140", "03/02/2024")
    assert (got.when, got.basis) == (dt.date(2024, 2, 3), dates.PRINTED)


def test_a_checked_facts_date_comes_only_from_the_words_it_cites(pack: MergedPack) -> None:
    """The reader's call has no lines: a pointer the cited words do not print gives no date."""
    ordered, _ = laid_out(CARD)
    field = dates.date_field(pack, KIND)
    assert field is not None
    ids = [w for w, _ in ordered[:3]]
    for pointed, want in (("12.6.88", None), ("12.5.86", dt.date(1986, 5, 12))):
        got = date_repair.resolve_fact_event_date(
            KIND, {field: pointed}, ids, ordered, set(), pack, allow_century=True, anchor=ANCHOR
        )
        assert got[0] == want
