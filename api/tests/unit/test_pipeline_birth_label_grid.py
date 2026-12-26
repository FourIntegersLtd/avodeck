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
}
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
    return layout not in ("before_visit", "after_visit") or separator == "empty"


def over_marked(separator: str, layout: str, recorded: str) -> bool:
    """Knowingly left undated and marked although a person could read the visit date (a wrong unmarked date is not
    accepted; this is):
    - "different day recorded": the labelled date is not the recorded date of birth, on any layout with a visit date;
    - "label alone": `DOB` / `14/03/1969` / `01/06/2019 TSH 4` with no date of birth recorded;
    - "visit then label": `01/06/2019 DOB` / `14/03/1969 TSH 4` with no date of birth recorded;
    - "empty field": `DOB ( ) 14/03/1969 01/06/2019 TSH 4` and the same after the visit date, none recorded."""
    return doubtful(separator, layout, recorded) and layout != "date_opens_next_line"


@pytest.fixture(scope="module")
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


def boxes(lines: dict[str, int]) -> list[tuple[str, list[float]]]:
    return [(w, [0, 10 * n, 1, 10 * n, 1, 10 * n + 5, 0, 10 * n + 5]) for w, n in lines.items()]


def answers(
    pack: MergedPack, rows: list[str], cite_line: bool, born: list[dt.date]
) -> list[tuple[str, dt.date | None, str | None]]:
    """Every path's (date, basis) as it would be stored after it."""
    ordered, lines = laid_out(rows)
    last = max(lines.values())
    fact = [w for w, _ in ordered if lines[w] == last] if cite_line else [w for w, _ in ordered][-2:]
    got = date_repair.date_a_fact(KIND, {}, fact, ordered, set(), lines, pack, anchor=ANCHOR, dates_of_birth=born)
    out = [("ingest", got.when, got.basis)]
    printed_visit = any(V in row for row in rows)
    starts = [(None, None), (BIRTH, "printed"), (BIRTH, "line_above")] + ([(VISIT, "printed")] if printed_visit else [])
    for (stored, basis), has_words in itertools.product(starts, (True, False)):
        now = date_repair.repaired(
            KIND, {}, fact, ordered, set(), lines, pack, stored=stored, basis=basis, has_words=has_words,
            checked=False, anchor=ANCHOR, dates_of_birth=born,
        )  # fmt: skip
        state = (stored, basis) if now is None else (now.when, now.basis)
        out.append((f"repair of {stored} {basis}, words {has_words}", *state))
    checking: Any = date_repair.resolve_fact_event_date(
        KIND, {}, fact, ordered, set(), pack, allow_century=True, anchor=ANCHOR, dates_of_birth=born,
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
            assert when != BIRTH, where
            assert when in (None, VISIT), where
            if unsure:
                assert basis == dates.PLEASE_CHECK, (*where, when, basis)
            elif when is None and path != "checking":  # checking reads only the cited words, and adds nothing
                assert basis == dates.PLEASE_CHECK or path.startswith("repair of None"), (*where, basis)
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
