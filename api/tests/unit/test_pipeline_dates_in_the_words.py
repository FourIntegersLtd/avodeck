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


def test_another_lines_date_is_kept_and_marked_to_check(pack: MergedPack) -> None:
    for cited, other, when in (
        ("TSH 4.1", "12.5.86", dt.date(1986, 5, 12)),
        ("TSH 8.9", "26.10.87", None),  # printed below the fact: nothing to keep at first reading
        ("seen again", "12.5.86", dt.date(1986, 5, 12)),
    ):
        got = date_of(pack, CARD, cited, other)
        assert (got.when, got.basis) == (when, dates.PLEASE_CHECK)


def test_a_date_below_the_fact_is_refused(pack: MergedPack) -> None:
    page = ["TSH 4.1", "nothing else", "Printed 04/11/2024"]
    assert date_of(pack, page, "TSH 4.1", "04/11/2024").basis == dates.PLEASE_CHECK


def test_a_date_in_the_heading_well_above_a_table_is_read(pack: MergedPack) -> None:
    page = ["Collected 03/02/2024 Reported 05/02/2024", "Test Result", "TSH 4.1", "Sodium 140"]
    got = date_of(pack, page, "Sodium 140", "03/02/2024")
    assert (got.when, got.basis) == (dt.date(2024, 2, 3), dates.PRINTED)


def test_a_date_after_the_value_on_its_line_is_read(pack: MergedPack) -> None:
    page = ["Collected 01/02/2024", "Sodium 140 mmol/L 12/03/2024"]
    assert date_of(pack, page, "Sodium 140", "12/03/2024").when == dt.date(2024, 3, 12)


@pytest.mark.parametrize("label", ["", "Date: ", "Tue "])
def test_an_earlier_visits_date_is_kept_and_marked_however_the_visit_line_opens(pack: MergedPack, label: str) -> None:
    page = [f"{label}12/05/2020 seen", "TSH 1.1", f"{label}19/09/2020 seen", "TSH 4.1"]
    earlier = date_of(pack, page, "TSH 4.1", "12/05/2020")
    assert (earlier.when, earlier.basis) == (dt.date(2020, 5, 12), dates.PLEASE_CHECK)
    assert date_of(pack, page, "TSH 4.1", "19/09/2020").when == dt.date(2020, 9, 19)


@pytest.mark.parametrize(
    ("page", "cited"),
    [
        (["12/05/2021 Consultation", "BP 140/90 (previous 01/02/2020)"], "BP 140/90"),
        (["12/05/2021 Consultation", "BP 140/90 (previous 01/02/2020)"], "BP 140/90 (previous 01/02/2020)"),
        (["12/05/2021 Consultation", "Review due 14/06/2021 bloods"], "bloods"),
        (["12/05/2021 Consultation", "Review due 14/06/2021 bloods"], "Review due 14/06/2021 bloods"),
        (["12/05/2021 Consultation", "Since 01/05/2021 chest pain", "BP 140/90"], "BP 140/90"),
    ],
)
def test_another_date_near_the_fact_does_not_cost_it_its_own(pack: MergedPack, page: list[str], cited: str) -> None:
    got = date_of(pack, page, cited, "12/05/2021")
    assert (got.when, got.basis) == (dt.date(2021, 5, 12), dates.PRINTED)


@pytest.mark.parametrize("cited", ["TSH 8.9", "12.5.86 TSH 8.9"])
def test_a_short_year_the_model_wrote_in_full_is_read_from_the_page(pack: MergedPack, cited: str) -> None:
    got = date_of(pack, CARD, cited, "12/05/1986")
    assert (got.when, got.basis) == (dt.date(1986, 5, 12), dates.PRINTED_CENTURY)
    assert date_of(pack, CARD, cited, "12/05/1988").basis == dates.PLEASE_CHECK


@pytest.mark.parametrize("line", ["12/05/ 86", "12 /05/ 86", "12/ 05/86"])
def test_a_date_read_as_two_or_three_words_is_found(pack: MergedPack, line: str) -> None:
    ordered, lines = laid_out([f"{line} TSH 8.9"])
    field = dates.date_field(pack, KIND)
    assert field is not None
    ids = [w for w, _ in ordered[-2:]]

    def read(pointed: str) -> date_repair.Dated:
        return date_repair.date_a_fact(KIND, {field: pointed}, ids, ordered, set(), lines, pack, anchor=ANCHOR)

    got = read("12/05/86")
    assert (got.when, got.basis) == (dt.date(1986, 5, 12), dates.PRINTED_CENTURY)
    assert list(got.date_word_ids) == [w for w, _ in ordered[:-2]]
    assert read("12/06/86").basis == dates.PLEASE_CHECK


@pytest.mark.parametrize(
    "between",
    [
        ["LMP: 01/05/2021"],
        ["Onset: 01/05/2021 chest pain"],
        ["Review: 14/06/2021"],
        ["chest pain since", "01/05/2021 and cough"],
        ["Tue 01/06/2021 seen"],
    ],
)
def test_a_dated_line_between_keeps_the_pointed_date_and_marks_it(pack: MergedPack, between: list[str]) -> None:
    got = date_of(pack, ["12/05/2021 Consultation", *between, "BP 140/90"], "BP 140/90", "12/05/2021")
    assert (got.when, got.basis) == (dt.date(2021, 5, 12), dates.PLEASE_CHECK)


@pytest.mark.parametrize(
    ("heading", "basis"),
    [
        (["Collected: 12/05/2021", "Reported: 13/05/2021 14:20"], dates.PRINTED),
        (["Collected: 12/05/2021", "Reported: 13/05/2021 Dr B"], dates.PRINTED),
        (["Collected: 12/05/2021", "Lab No 1234", "Reported: 13/05/2021"], dates.PLEASE_CHECK),
    ],
)
def test_a_collected_date_is_never_lost_to_the_reported_one(pack: MergedPack, heading: list[str], basis: str) -> None:
    got = date_of(pack, [*heading, "TSH 4"], "TSH 4", "12/05/2021")
    assert (got.when, got.basis) == (dt.date(2021, 5, 12), basis)


def test_dated_lines_of_one_heading_are_all_read(pack: MergedPack) -> None:
    page = ["Requested 08/02/2021", "Examination date 15/02/2021", "Reported 16/02/2021", "Findings", "Normal"]
    for printed, day in (("08/02/2021", 8), ("15/02/2021", 15), ("16/02/2021", 16)):
        assert date_of(pack, page, "Normal", printed).when == dt.date(2021, 2, day)


def test_each_columns_date_in_a_heading_of_dates_is_read(pack: MergedPack) -> None:
    page = ["12/03/2024 13/04/2024", "TSH 4.1 4.3"]
    assert date_of(pack, page, "TSH 4.1", "12/03/2024").when == dt.date(2024, 3, 12)
    assert date_of(pack, page, "TSH 4.1", "13/04/2024").when == dt.date(2024, 4, 13)


def test_a_birth_date_never_dates_a_fact(pack: MergedPack) -> None:
    ordered, lines = laid_out(["DOB 14/03/1969", "TSH 4.1"])
    field = dates.date_field(pack, KIND)
    assert field is not None
    got = date_repair.date_a_fact(
        KIND, {field: "14/03/1969"}, ["w3", "w4"], ordered, set(), lines, pack,
        anchor=ANCHOR, dates_of_birth=[dt.date(1969, 3, 14)],
    )  # fmt: skip
    assert (got.when, got.basis) == (None, dates.PLEASE_CHECK)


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
