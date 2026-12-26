"""One rule over every way a page sets out a birth label (F12): a fact is never given the labelled date; where that
reading is doubtful it gets no date without `please_check`; and every labelled birth date is stripped before AI calls.
Pure functions, made-up lines. B is the labelled date, V the visit date."""

from __future__ import annotations

import datetime as dt
import itertools
import time
from typing import Any

import pytest

from app.core.packs import MergedPack, default_library
from app.features.pipeline import date_repair, dates
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_entries import laid_out

ANCHOR = dt.date(2026, 1, 10)
KIND = "result"
B, V = "14/03/1969", "01/06/2019"
BIRTH, VISIT = dt.date(1969, 3, 14), dt.date(2019, 6, 1)
LABELS = ("DOB", "Date of birth", "Born", "Born on")
# name: (what follows the label, how the date is written)
SEPARATORS = {
    "none": ("", "{}"),
    "colon": (":", "{}"),
    "dash": (" -", "{}"),
    "round": ("", "({})"),
    "square": ("", "[{}]"),
    "empty": (" ( )", "{}"),
    "bar": (" |", "{}"),
    "empty square": (" [ ]", "{}"),
    "brace": ("", "{{{}}}"),
    "angle": ("", "<{}>"),
    "equals": (" =", "{}"),
    "underscores": (" ____", "{}"),
}
EMPTY = ("empty", "empty square")
LAYOUTS = ("before_visit", "after_visit", "date_opens_next_line", "label_alone", "visit_then_label")
RECORDED = {"equal": [BIRTH], "different": [dt.date(1970, 1, 1)], "none": []}


def page(label: str, separator: str, layout: str) -> list[str]:
    after, shape = SEPARATORS[separator]
    said, born = f"{label}{after}", shape.format(B)
    return {
        "before_visit": [f"{said} {born} {V} TSH 4"],
        "after_visit": [f"{V} {said} {born} TSH 4"],
        "date_opens_next_line": [f"Notes {said}", f"{born} TSH 4"],
        "label_alone": [said, born, f"{V} TSH 4"],
        "visit_then_label": [f"{V} {said}", f"{born} TSH 4"],
    }[layout]


def doubtful(separator: str, layout: str, recorded: str) -> bool:
    """Whether a person could not be sure the labelled date is the date of birth. The recorded one always is."""
    if recorded == "equal":
        return False
    if recorded == "different":
        return True
    return layout not in ("before_visit", "after_visit") or separator in EMPTY


def follows(separator: str, layout: str) -> bool:
    """The label has no date of its own: the date opens another line, or an empty field stands between."""
    return separator in EMPTY or layout not in ("before_visit", "after_visit")


def kept(separator: str, layout: str, recorded: str) -> bool:
    """A date of birth is recorded and it is not B, which only follows the label: B may date a fact, marked."""
    return recorded == "different" and follows(separator, layout)


def over_marked(separator: str, layout: str, recorded: str) -> bool:
    """Knowingly left undated and marked although a person could read the visit date (a wrong unmarked date is not
    accepted; this is):
    - "different day recorded": the labelled date is not the recorded date of birth, on any layout with a visit date;
    - "label alone": `DOB` / `14/03/1969` / `01/06/2019 TSH 4` with no date of birth recorded;
    - "visit then label": `01/06/2019 DOB` / `14/03/1969 TSH 4` with no date of birth recorded;
    - "empty field": `DOB ( ) 14/03/1969 01/06/2019 TSH 4` and the same after the visit date, none recorded."""
    if kept(separator, layout, recorded):
        return False
    return doubtful(separator, layout, recorded) and layout != "date_opens_next_line"


@pytest.fixture(scope="module")
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


def boxes(lines: dict[str, int]) -> list[tuple[str, list[float]]]:
    return [(w, [0, 10 * n, 1, 10 * n, 1, 10 * n + 5, 0, 10 * n + 5]) for w, n in lines.items()]


def answers(
    pack: MergedPack, rows: list[str], cite_line: bool, born: list[dt.date], pointed: str | None = None
) -> list[tuple[str, dt.date | None, str | None]]:
    """Every path's (date, basis) as it would be stored after it."""
    ordered, lines = laid_out(rows)
    last = max(lines.values())
    fact = [w for w, _ in ordered if lines[w] == last] if cite_line else [w for w, _ in ordered][-2:]
    fields = {"date": pointed} if pointed else {}
    got = date_repair.date_a_fact(KIND, fields, fact, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    out = [("ingest", got.when, got.basis)]
    printed_visit = any(V in row for row in rows)
    starts = [(None, None), (BIRTH, "printed"), (BIRTH, "line_above"), (BIRTH, "please_check")]
    starts += [(VISIT, "printed")] if printed_visit else []
    for (stored, basis), has_words in itertools.product(starts, (True, False)):
        now = date_repair.repaired(
            KIND, fields, fact, ordered, set(), lines, pack, stored=stored, basis=basis, has_words=has_words,
            checked=False, anchor=ANCHOR, dates_of_birth=born,
        )  # fmt: skip
        state = (stored, basis) if now is None else (now.when, now.basis)
        out.append((f"repair of {stored} {basis}, words {has_words}", *state))
    checking: Any = date_repair.resolve_fact_event_date(
        KIND, fields, fact, ordered, set(), pack, allow_century=True, anchor=ANCHOR, dates_of_birth=born,
        boxes=boxes(lines),
    )  # fmt: skip
    out.append(("checking", *checking))
    return out


CELLS = list(itertools.product(LABELS, SEPARATORS, LAYOUTS, RECORDED))


@pytest.mark.parametrize(("label", "separator", "layout", "recorded"), CELLS)
def test_a_birth_label_never_dates_a_fact_and_doubt_is_never_silent(
    pack: MergedPack, label: str, separator: str, layout: str, recorded: str
) -> None:
    rows = page(label, separator, layout)
    unsure = doubtful(separator, layout, recorded)
    for cite_line in (False, True):
        for path, when, basis in answers(pack, rows, cite_line, RECORDED[recorded]):
            where = (path, "line cited" if cite_line else "value cited", rows)
            may_be_born = kept(separator, layout, recorded)
            assert may_be_born or when != BIRTH, where
            assert when in (None, VISIT) or may_be_born, where
            # the visit date printed past the label, with nothing doubtful up to the fact, needs no mark
            clear = may_be_born and when == VISIT and layout in ("before_visit", "label_alone")
            # checking reads no line above, so there the label may not be why the fact has no date
            clear = clear or (may_be_born and path == "checking" and when is None)
            if unsure and not clear:
                assert basis == dates.PLEASE_CHECK, (*where, when, basis)
            elif when is None and path.startswith("repair of 19"):  # a date taken back leaves its mark
                assert basis == dates.PLEASE_CHECK, (*where, basis)
            if path == "ingest" and over_marked(separator, layout, recorded):
                assert (when, basis) == (None, dates.PLEASE_CHECK), where
            if path == "ingest" and not unsure and V in " ".join(rows):
                assert when == VISIT, where


@pytest.mark.parametrize(("label", "separator", "layout"), list(itertools.product(LABELS, SEPARATORS, LAYOUTS)))
def test_every_labelled_birth_date_is_stripped_before_ai_calls(
    pack: MergedPack, label: str, separator: str, layout: str
) -> None:
    text = " ".join(page(label, separator, layout))
    spans = [text[a:b] for a, b, kind in pack.identifier_recognisers()(text) if kind == "DATE_OF_BIRTH"]
    assert spans == [B], text


@pytest.mark.parametrize("text", ["Born, 14/03/1969", "Baby born. 12/05/2019", "(twin born) 12/05/2019"])
def test_prose_that_only_holds_the_word_born_is_no_label(pack: MergedPack, text: str) -> None:
    assert [k for _, _, k in pack.identifier_recognisers()(text) if k == "DATE_OF_BIRTH"] == []


@pytest.mark.parametrize("label", ["born", "born on", "DOB"])
def test_a_long_run_of_spaces_after_a_label_takes_no_time(pack: MergedPack, label: str) -> None:
    started = time.perf_counter()
    pack.identifier_recognisers()(f"{label}{' ' * 20000}x")
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("pointed", [V, B])
@pytest.mark.parametrize(
    ("label", "separator", "layout", "recorded"),
    list(itertools.product(("DOB", "Born"), ("colon", "round", "empty square"), LAYOUTS, RECORDED)),
)
def test_a_pointer_never_brings_the_labelled_date_in(
    pack: MergedPack, label: str, separator: str, layout: str, recorded: str, pointed: str
) -> None:
    rows = page(label, separator, layout)
    for path, when, basis in answers(pack, rows, False, RECORDED[recorded], pointed):
        may_be_born = kept(separator, layout, recorded)
        assert may_be_born or when != BIRTH, (path, rows)
        assert when in (None, VISIT) or may_be_born, (path, rows)
        clear = may_be_born and when == VISIT and layout in ("before_visit", "label_alone")
        clear = clear or (may_be_born and path == "checking" and when is None)
        if doubtful(separator, layout, recorded) and not clear:
            assert basis == dates.PLEASE_CHECK, (path, rows, when, basis)


FAR = ["{visit} seen here", "{label}", "02/07/2019 review", "fasting", "TSH 4"]


@pytest.mark.parametrize("recorded", RECORDED)
@pytest.mark.parametrize("label", ["DOB", "Date of birth:", "Born"])
def test_a_doubtful_birth_date_between_the_date_and_the_fact_is_never_silent(
    pack: MergedPack, label: str, recorded: str
) -> None:
    ordered, lines = laid_out([row.format(visit=V, label=label) for row in FAR])
    fact = [w for w, _ in ordered][-2:]
    fields = {"date": V}
    born = RECORDED[recorded]
    got = date_repair.date_a_fact(KIND, fields, fact, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    # With a date of birth recorded, the other date after the label is no birth date: the visit date is kept, marked.
    assert (got.when, got.basis) == (VISIT if born else None, dates.PLEASE_CHECK)
    for has_words in (True, False):
        for stored_basis in ("printed", "please_check"):
            now = date_repair.repaired(
                KIND, fields, fact, ordered, set(), lines, pack, stored=VISIT, basis=stored_basis,
                has_words=has_words, checked=False, anchor=ANCHOR, dates_of_birth=born,
            )  # fmt: skip
            state = (VISIT, stored_basis) if now is None else (now.when, now.basis)
            assert state[1] == dates.PLEASE_CHECK, (stored_basis, has_words, state)


@pytest.mark.parametrize("stored_basis", ["printed", "line_above", "please_check"])
def test_the_repair_never_changes_the_date_of_a_checked_fact(pack: MergedPack, stored_basis: str) -> None:
    ordered, lines = laid_out([f"DOB {B}", "TSH 4"])
    for stored in (BIRTH, VISIT):
        now = date_repair.repaired(
            KIND, {}, ["w3", "w4"], ordered, set(), lines, pack, stored=stored, basis=stored_basis, has_words=False,
            checked=True, anchor=ANCHOR, dates_of_birth=[BIRTH],
        )  # fmt: skip
        assert now is None


@pytest.mark.parametrize("written", ["14/03/69", "14 March 1969", "14-Mar-1969"])
@pytest.mark.parametrize("layout", ["before_visit", "date_opens_next_line", "label_alone"])
@pytest.mark.parametrize("recorded", RECORDED)
def test_a_birth_date_written_other_ways_is_never_given_and_a_stored_one_is_taken_back(
    pack: MergedPack, written: str, layout: str, recorded: str
) -> None:
    rows = [row.replace(B, written) for row in page("DOB", "colon", layout)]
    for path, when, basis in answers(pack, rows, False, RECORDED[recorded]):
        if kept("colon", layout, recorded) and when == BIRTH:
            assert basis == dates.PLEASE_CHECK, (path, rows)
        else:
            assert when != BIRTH, (path, rows, basis)


def test_a_birth_date_stored_with_a_mark_is_cleared_and_keeps_it(pack: MergedPack) -> None:
    ordered, lines = laid_out([f"DOB {B}", "TSH 4"])
    for born in ([], [BIRTH]):
        now = date_repair.repaired(
            KIND, {}, ["w3", "w4"], ordered, set(), lines, pack, stored=BIRTH, basis="please_check", has_words=True,
            checked=False, anchor=ANCHOR, dates_of_birth=born,
        )  # fmt: skip
        assert now is not None
        assert (now.when, now.basis) == (None, dates.PLEASE_CHECK)


@pytest.mark.parametrize("sep", ["_", "=", " (", " [ ]", "{", "<", "_ "])
def test_long_runs_of_the_new_separators_take_no_time(pack: MergedPack, sep: str) -> None:
    started = time.perf_counter()
    for label in ("born", "DOB"):
        pack.identifier_recognisers()(f"{label}{sep * 20000}x")
    assert time.perf_counter() - started < 1.0


BLANK = ["DOB:", f"{V} Consultation", "note", f"{V} TSH 4"]
EXAMPLE = [f"{V} seen here", "DOB", "02/07/2019 review", "fasting", "TSH 4"]


def both(
    pack: MergedPack, rows: list[str], born: list[dt.date], pointed: str | None, stored: str = "printed"
) -> tuple[tuple[Any, Any], tuple[Any, Any]]:
    """The last "TSH 4": at ingest, and after a repair of the visit date stored as `stored`."""
    ordered, lines = laid_out(rows)
    fact = [w for w, _ in ordered][-2:]
    fields = {"date": pointed} if pointed else {}
    got = date_repair.date_a_fact(KIND, fields, fact, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    now = date_repair.repaired(
        KIND, fields, fact, ordered, set(), lines, pack, stored=VISIT, basis=stored, has_words=False, checked=False,
        anchor=ANCHOR, dates_of_birth=born,
    )  # fmt: skip
    return (got.when, got.basis), ((VISIT, stored) if now is None else (now.when, now.basis))


@pytest.mark.parametrize("label", ["DOB:", "DOB ____", "DOB [ ]"])
@pytest.mark.parametrize("pointed", [None, V])
def test_page_one_a_date_after_an_empty_label_is_kept_and_marked_when_the_birth_date_is_recorded(
    pack: MergedPack, label: str, pointed: str | None
) -> None:
    ingest, repair = both(pack, [label, *BLANK[1:]], [BIRTH], pointed)
    assert ingest == repair == (VISIT, dates.PLEASE_CHECK)


def test_page_one_is_undated_and_marked_with_no_date_of_birth(pack: MergedPack) -> None:
    ingest, repair = both(pack, BLANK, [], None)
    assert ingest == (VISIT, "printed") or ingest == (None, dates.PLEASE_CHECK)
    assert repair[1] == dates.PLEASE_CHECK or repair == (VISIT, "printed")


def test_page_two_a_second_run_changes_nothing(pack: MergedPack) -> None:
    ordered, lines = laid_out([f"DOB {B}", "note", f"{V} TSH 4"])
    fact = [w for w, _ in ordered][-2:]
    state: tuple[Any, Any] = (BIRTH, "printed")
    seen = []
    for _ in range(2):
        now = date_repair.repaired(
            KIND, {"date": V}, fact, ordered, set(), lines, pack, stored=state[0], basis=state[1], has_words=True,
            checked=False, anchor=ANCHOR,
        )  # fmt: skip
        state = state if now is None else (now.when, now.basis)
        seen.append(state)
    assert seen[0] == seen[1] and seen[0][0] == VISIT


@pytest.mark.parametrize("born", [[], [BIRTH]], ids=["none", "recorded"])
@pytest.mark.parametrize("pointed", [None, V])
def test_page_three_ingest_and_repair_give_the_same_date_and_basis(
    pack: MergedPack, born: list[dt.date], pointed: str | None
) -> None:
    ordered, lines = laid_out(EXAMPLE)
    fact = [w for w, _ in ordered][-2:]
    fields = {"date": pointed} if pointed else {}
    got = date_repair.date_a_fact(KIND, fields, fact, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    now = date_repair.repaired(
        KIND, fields, fact, ordered, set(), lines, pack, stored=got.when, basis=got.basis,
        has_words=bool(got.date_word_ids), checked=False, anchor=ANCHOR, dates_of_birth=born,
    )  # fmt: skip
    assert now is None or (now.when, now.basis) == (got.when, got.basis)
    if pointed and born:
        assert (got.when, got.basis) == (VISIT, dates.PLEASE_CHECK)
    elif not born:
        assert (got.when, got.basis) == (None, dates.PLEASE_CHECK)


def test_page_four_born_before_a_number_of_weeks_is_no_birth_date(pack: MergedPack) -> None:
    for line in (f"Baby born <37 weeks {V} TSH 4", f"Baby born 37 weeks {V} TSH 4"):
        ordered, lines = laid_out([line])
        fact = [w for w, _ in ordered][-2:]
        got = date_repair.date_a_fact(KIND, {}, fact, ordered, set(), lines, pack, anchor=ANCHOR)
        assert (got.when, got.basis) == (VISIT, "line_above"), line


def test_page_five_a_mark_stays_where_the_label_follows_the_date(pack: MergedPack) -> None:
    ordered, lines = laid_out([B, "Born", "TSH 4"])
    fact = [w for w, _ in ordered][-2:]
    now = date_repair.repaired(
        KIND, {}, fact, ordered, set(), lines, pack, stored=BIRTH, basis="please_check", has_words=True,
        checked=False, anchor=ANCHOR,
    )  # fmt: skip
    assert now is None or now.basis == dates.PLEASE_CHECK
