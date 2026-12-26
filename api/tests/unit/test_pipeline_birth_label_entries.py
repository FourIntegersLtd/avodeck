"""Birth labels and entries, year-first dates, what is stripped before AI calls, and what stays in memory.
Made-up lines only."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.core.ai import pii
from app.core.packs import MergedPack, default_library
from app.features.pipeline import date_repair, dates, extract
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_entries import laid_out, whole

ANCHOR = dt.date(2026, 1, 10)
BIRTH, VISIT = dt.date(1969, 3, 14), dt.date(2019, 6, 1)
V = "01/06/2019"
# a label with no date of its own, then the visit
PAGES = {
    "blank line": ["DOB ____", f"{V} Consultation"],
    "blank same line": [f"DOB ________ {V} Consultation"],
    "born equals": ["Born =", f"{V} Consultation"],
    "label alone": ["DOB:", f"{V} Consultation"],
}


@pytest.fixture(scope="module")
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


def entry(pack: MergedPack, rows: list[str], born: list[dt.date]) -> tuple[Any, ...]:
    """As read, then what the repair leaves after one run and after two."""
    ordered, lines = laid_out([*rows, "discussed and agreed"])  # the visit date is not in the page's footer
    piece = whole(ordered)
    read = extract.entry_date(piece, ordered, set(), pack, born, lines, len(ordered), anchor=ANCHOR)
    state, seen = read, []
    for _ in range(2):
        got = extract.repair_entry_row(
            piece, ordered, set(), lines, pack, stored=state[0], basis=state[1], dates_of_birth=born, anchor=ANCHOR,
            page_size=len(ordered), page_entries=[piece],
        )  # fmt: skip
        state = state if got is None else got[0][1:]
        seen.append(state)
    return read, *seen


@pytest.mark.parametrize("name", [n for n in PAGES if n != "blank same line"])  # written on the label: below
def test_an_entry_after_an_empty_label_is_kept_and_marked_with_the_birth_date_recorded(
    pack: MergedPack, name: str
) -> None:
    assert entry(pack, PAGES[name], [BIRTH]) == ((VISIT, dates.PLEASE_CHECK),) * 3


@pytest.mark.parametrize("name", PAGES)
def test_an_entry_after_an_empty_label_is_undated_and_marked_with_none_recorded(pack: MergedPack, name: str) -> None:
    assert entry(pack, PAGES[name], []) == ((None, dates.PLEASE_CHECK),) * 3


@pytest.mark.parametrize(
    "line",
    [
        "DOB 14/03/1969-58 yrs",
        "DOB: 14/03/1969/2 seen",
        "DOB 14/03/19691 x",
        "Date of birth 14 March 1969-57 yrs",
        "DOB 14 March 1969/1/2",
        "DOB 14 March 1969-01-02",
        "DOB 14 March 1969.10.30",
        "DOB 14 Mar 69-01/02/2020",
    ],
)
@pytest.mark.parametrize("born", [[], [BIRTH]], ids=["none", "recorded"])
def test_a_birth_date_with_digits_after_it_is_stripped(pack: MergedPack, line: str, born: list[dt.date]) -> None:
    got = pii.strip(line, pack=pack, dates_of_birth=born).text
    assert "14/03" not in got and "14 March" not in got and "14 Mar" not in got


def fact(pack: MergedPack, rows: list[str], born: list[dt.date]) -> tuple[Any, Any]:
    ordered, lines = laid_out(rows)
    ids = [w for w, _ in ordered][-2:]
    got = date_repair.date_a_fact("result", {}, ids, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    return got.when, got.basis


def test_under_37_weeks_is_no_birth_date(pack: MergedPack) -> None:
    assert fact(pack, [f"Baby born <37 weeks {V} TSH 4"], [])[0] == VISIT


def test_a_date_that_starts_with_the_year_is_year_month_day(pack: MergedPack) -> None:
    for text, day in (("2019-06-01", VISIT), ("1969-03-14", BIRTH), ("2019/06/01", VISIT)):
        assert [d.value for d in dates.find([("w1", text)], pack)] == [day]
    assert dates.find([("w1", "2019-13-01")], pack) == []
    assert dates.find([("w1", "2019-02-30")], pack) == []
    assert fact(pack, ["2019-06-01 TSH 4"], [])[0] == VISIT


def test_a_year_first_birth_date_is_compared_as_the_recorded_one(pack: MergedPack) -> None:
    assert fact(pack, ["DOB:", "1969-03-04", "TSH 4"], [dt.date(1969, 3, 4)]) == (None, None)


@pytest.mark.parametrize("written", ["2019-06-01T10:00", "2019-06-01 10:00", "(2019-06-01)", '"2019-06-01"'])
def test_a_year_first_date_with_more_around_it_is_still_year_first(pack: MergedPack, written: str) -> None:
    assert dates.read_date(written, pack) == VISIT


# the date follows the label on the same line through only a blank field: written on the label, and marked
ON_THE_LABEL = [
    [f"DOB ____ {V} TSH 4"],
    [f"DOB ________ {V}", "TSH 4"],
    [f"born < {V}", "TSH 4"],
    [f"Born = {V}", "TSH 4"],
    [f"weeks born < {V}", "TSH 4"],
    [f"DOB [ ] {V}", "TSH 4"],
    # the blank glued to the label, or behind its punctuation
    [f"DOB:____ {V} TSH 4"],
    [f"DOB____ {V} TSH 4"],
    [f"DOB : ____ {V} TSH 4"],
    [f"DOB ____: {V} TSH 4"],
    [f"DOB - ____ {V} TSH 4"],
    [f"Born= {V}", "TSH 4"],
    [f"DOB:= {V}", "TSH 4"],
    [f"born< {V}", "TSH 4"],
]


@pytest.mark.parametrize("rows", ON_THE_LABEL, ids=lambda rows: rows[0])
@pytest.mark.parametrize("born", [[], [BIRTH]], ids=["none", "recorded"])
def test_a_date_after_only_a_blank_field_is_withheld_and_marked_for_facts_and_entries(
    pack: MergedPack, rows: list[str], born: list[dt.date]
) -> None:
    assert fact(pack, rows, born) == (None, dates.PLEASE_CHECK)
    ordered, lines = laid_out(rows)
    piece = whole(ordered)
    read = extract.entry_date(piece, ordered, set(), pack, born, lines, len(ordered), anchor=ANCHOR)
    assert read == (None, dates.PLEASE_CHECK)
    got = extract.repair_entry_row(
        piece, ordered, set(), lines, pack, stored=None, basis=read[1], dates_of_birth=born, anchor=ANCHOR,
        page_size=len(ordered), page_entries=[piece],
    )  # fmt: skip
    assert got is None


@pytest.mark.parametrize("born", [[], [BIRTH]], ids=["none", "recorded"])
def test_a_refused_fact_keeps_its_mark_on_a_label_page(pack: MergedPack, born: list[dt.date]) -> None:
    ordered, lines = laid_out(["14/03/1969 Reported: DOB:", "TSH 4"])
    ids = [w for w, _ in ordered][-2:]
    state: tuple[Any, Any] = (None, dates.PLEASE_CHECK)
    for _ in range(2):
        now = date_repair.repaired(
            "result", {"date": "14/03/1969"}, ids, ordered, set(), lines, pack, stored=state[0], basis=state[1],
            has_words=False, checked=False, anchor=ANCHOR, dates_of_birth=born,
        )  # fmt: skip
        state = state if now is None else (now.when, now.basis)
        assert state[1] == dates.PLEASE_CHECK


def test_no_page_words_stay_in_memory_after_a_page_is_dated(pack: MergedPack) -> None:
    entry(pack, PAGES["label alone"], [BIRTH])
    fact(pack, PAGES["label alone"] + ["TSH 4"], [])
    ordered, lines = laid_out(["DOB:", "TSH 4"])
    date_repair.resolve_fact_event_date("result", {}, ["w2", "w3"], ordered, set(), pack, allow_century=True)
    dates.find(ordered, pack)
    assert dates.kept_page_reads() == 0


# the entry is the last line, and prints again the doubtful date written above it
REPEATED: list[tuple[list[str], list[list[dt.date]]]] = [
    ([f"DOB ____ {V}", f"{V} TSH 4"], [[], [BIRTH]]),
    (["DOB ____", f"{V} Reported", f"{V} TSH 4"], [[]]),
]


@pytest.mark.parametrize(("rows", "born"), [(rows, b) for rows, recorded in REPEATED for b in recorded])
def test_an_entry_that_repeats_a_doubtful_date_above_it_is_marked(
    pack: MergedPack, rows: list[str], born: list[dt.date]
) -> None:
    ordered, lines = laid_out(rows)
    piece = whole(ordered, len(ordered) - 2)
    read = extract.entry_date(piece, ordered, set(), pack, born, lines, len(ordered), anchor=ANCHOR)
    assert read == (None, dates.PLEASE_CHECK)


def test_the_entry_repair_keeps_the_mark_when_it_fills_a_date_on_a_label_page(pack: MergedPack) -> None:
    ordered, lines = laid_out(["02.07.19 DOB", "TSH 4"])
    piece = whole(ordered)
    got = extract.repair_entry_row(
        piece, ordered, set(), lines, pack, stored=None, basis=dates.PLEASE_CHECK, dates_of_birth=[], anchor=ANCHOR,
        page_size=len(ordered), page_entries=[piece],
    )  # fmt: skip
    assert got is None or got[0][2] == dates.PLEASE_CHECK


@pytest.mark.parametrize("born", [[], [BIRTH]], ids=["none", "recorded"])
@pytest.mark.parametrize("first_line", ["DOB 14/03/1969", "Baby born well"])
def test_a_clear_birth_label_does_not_keep_a_two_digit_entry_marked(
    pack: MergedPack, first_line: str, born: list[dt.date]
) -> None:
    ordered, lines = laid_out([first_line, "12/06/18 Consultation", "discussed and agreed"])
    piece = whole(ordered)
    got = extract.repair_entry_row(
        piece, ordered, set(), lines, pack, stored=None, basis=dates.PLEASE_CHECK, dates_of_birth=born, anchor=ANCHOR,
        page_size=len(ordered), page_entries=[piece],
    )  # fmt: skip
    assert got is not None
    assert got[0][1:] == (dt.date(2018, 6, 12), dates.PRINTED_CENTURY)


def test_a_stored_birth_date_with_no_label_is_read_right_once(pack: MergedPack) -> None:
    ordered, lines = laid_out(["02.07.19", "TSH 4"])
    piece = whole(ordered)
    state: tuple[Any, Any] = (BIRTH, dates.PLEASE_CHECK)
    seen = []
    for _ in range(2):
        got = extract.repair_entry_row(
            piece, ordered, set(), lines, pack, stored=state[0], basis=state[1], dates_of_birth=[BIRTH],
            anchor=ANCHOR, page_size=len(ordered), page_entries=[piece],
        )  # fmt: skip
        state = state if got is None else got[0][1:]
        seen.append(state)
    assert seen == [(dt.date(2019, 7, 2), dates.PRINTED_CENTURY)] * 2


GLUED = ["DOB:14/03/1969", "DOB(14/03/1969)", "Born:14/03/1969", "D.O.B.14/03/1969", "Date of birth:14/03/1969"]


@pytest.mark.parametrize("line", GLUED)
def test_a_label_glued_to_its_date_is_still_a_birth_label(pack: MergedPack, line: str) -> None:
    words = [(f"w{i}", text) for i, text in enumerate(f"{line} TSH 4".split())]
    assert dates.has_birth_label(words, pack)


def test_a_page_with_no_label_has_no_birth_label(pack: MergedPack) -> None:
    words = [(f"w{i}", text) for i, text in enumerate("01/06/2019 TSH 4".split())]
    assert not dates.has_birth_label(words, pack)
