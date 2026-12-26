"""BLOCKS-003: a result's name, figure and unit must be printed on one line or table row (rule 2, F149).

A page's words can be stored column by column, so "Cholesterol 2.6 mU/L" can be an unbroken run of words although
2.6 mU/L is printed beside TSH. Every word here is made up; the field names come from the pack."""

from __future__ import annotations

import itertools
import math
import random
import re
from collections.abc import Callable, Sequence

import pytest

from app.core.ai import provenance
from app.core.focus_rules import ResultFields
from app.core.packs import default_library
from app.features.pipeline import result_rows
from app.features.pipeline.words import typed as typed_words
from tests.support.packs import BOTH, LAUNCH, Combo

HEIGHT = 0.12
PITCH = 0.2

TABLE = [("TSH", "2.6", "mU/L"), ("Cholesterol", "4.8", "mmol/L")]


def fields_of(combo: Combo = LAUNCH) -> ResultFields:
    found = default_library().combine(*combo.codes).focus_rule_facts().results
    assert found is not None
    return found


class Page:
    """Cells laid out by row and column; `by_column` stores the words column by column, as OCR may."""

    def __init__(self, table: Sequence[Sequence[str]], *, by_column: bool = False, degrees: float = 0.0) -> None:
        cells = [(r, c, text) for r, row in enumerate(table) for c, text in enumerate(row)]
        if by_column:
            cells.sort(key=lambda cell: (cell[1], cell[0]))
        turn = math.radians(degrees)
        self.words: dict[str, str] = {}
        boxes: list[tuple[str, list[float]]] = []
        for r, c, cell in cells:
            x = 1.0 + 2 * c
            for text in cell.split():  # a word space apart in a cell, a wide gap between cells
                word_id = f"w{len(self.words) + 1}"
                y, wide = 1 + PITCH * r, 0.05 * len(text)
                corners = [(x, y), (x + wide, y), (x + wide, y + HEIGHT), (x, y + HEIGHT)]
                box = [
                    v
                    for a, b in corners
                    for v in (a * math.cos(turn) - b * math.sin(turn), a * math.sin(turn) + b * math.cos(turn))
                ]
                self.words[word_id] = text
                boxes.append((word_id, box))
                x += wide + 0.05
        self.boxes = dict(boxes)
        self.layout = result_rows.Layout(boxes)

    def ids(self, *texts: str) -> list[str]:
        return [next(w for w, t in self.words.items() if t == text) for text in texts]

    def check(
        self, cited: Sequence[str], *, combo: Combo = LAUNCH, name: str = "", figure: str = "", unit: str = "",
        also: dict[str, str] | None = None, units: Sequence[str] = (), flags: Sequence[str] = (),
    ) -> result_rows.Checked:  # fmt: skip
        r = fields_of(combo)
        fields = {k: v for k, v in ((r.test, name), (r.value, figure), (r.unit, unit)) if k and v}
        return result_rows.check_result(
            r,
            {**fields, **(also or {})},
            " ".join(cited),
            self.ids(*cited),
            self.words,
            self.layout,
            units=units,
            flags=flags,
        )


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_figure_joined_to_another_rows_name_is_doubted_and_loses_the_name(combo: Combo) -> None:
    got = Page(TABLE).check(["2.6", "mU/L"], combo=combo, name="Cholesterol")
    assert got.doubt == result_rows.OTHER_ROW
    assert fields_of(combo).test in got.leave_out


def test_an_unbroken_run_of_words_over_two_rows_is_doubted() -> None:
    """The audit's fact: with the words stored by column, "Cholesterol 2.6 mU/L" ... is one run."""
    page = Page(TABLE, by_column=True)
    assert list(page.words.values())[1:3] == ["Cholesterol", "2.6"]
    for given in ({}, {"name": "Cholesterol"}, {"name": "Cholesterol", "figure": "2.6"}):
        assert page.check(["Cholesterol", "2.6"], **given).doubt == result_rows.OTHER_ROW  # type: ignore[arg-type]


def test_a_unit_from_another_row_is_doubted() -> None:
    got = Page(TABLE).check(["2.6"], name="TSH", unit="mmol/L")
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"unit"}))


def test_a_figure_that_is_not_in_the_cited_words_is_doubted() -> None:
    got = Page(TABLE).check(["2.6", "mU/L"], name="TSH", figure="4.8")
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"value"}))


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
@pytest.mark.parametrize("by_column", [False, True])
@pytest.mark.parametrize("degrees", [0.0, 3.0, -3.0, 90.0, 180.0])
def test_a_result_on_one_row_is_clean_however_the_page_was_stored_or_scanned(
    combo: Combo, by_column: bool, degrees: float
) -> None:
    page = Page(TABLE, by_column=by_column, degrees=degrees)
    for name, figure, unit in TABLE:
        assert page.check([figure], combo=combo, name=name, figure=figure, unit=unit) == result_rows.Checked()
        assert page.check([figure, unit], combo=combo, name=name) == result_rows.Checked()


@pytest.mark.parametrize("degrees", [3.0, -3.0])
def test_another_row_is_still_another_row_on_a_page_scanned_at_an_angle(degrees: float) -> None:
    page = Page(TABLE, degrees=degrees)
    assert page.check(["2.6", "mU/L"], name="Cholesterol").doubt == result_rows.OTHER_ROW


def test_a_name_with_no_value_is_doubted() -> None:
    page = Page(TABLE)
    assert page.check(["TSH"], name="TSH") == result_rows.Checked(result_rows.NO_VALUE)
    assert page.check(["TSH"], name="TSH", unit="mU/L").doubt == result_rows.NO_VALUE


def test_a_result_with_nothing_that_names_it_is_doubted() -> None:
    page = Page(TABLE)
    assert page.check(["TSH"]).doubt is not None
    assert page.check(["2.6", "mU/L"]).doubt is not None


def test_a_name_and_a_unit_with_no_figure_is_doubted_whether_or_not_the_unit_is_given() -> None:
    page = Page([("TSH", "mU/L")])
    assert page.check(["TSH", "mU/L"], name="TSH").doubt == result_rows.NO_VALUE
    assert page.check(["TSH", "mU/L"], name="TSH", unit="mU/L").doubt == result_rows.NO_VALUE


def test_a_finding_in_words_joined_to_another_rows_name_is_doubted() -> None:
    page = Page([("Culture", "Negative"), ("Serology", "Positive")], by_column=True)
    assert list(page.words.values()) == ["Culture", "Serology", "Negative", "Positive"]
    assert page.check(["Serology", "Negative"], name="Serology").doubt == result_rows.OTHER_ROW
    assert page.check(["Serology", "Negative"], name="Serology", figure="Negative").doubt == result_rows.OTHER_ROW
    assert page.check(["Negative"], name="Culture") == result_rows.Checked()


@pytest.mark.parametrize("sideways", [1, 3, 6])
def test_print_up_the_margin_does_not_tilt_the_page(sideways: int) -> None:
    page = Page(TABLE)
    boxes = [(w, page.boxes[w]) for w in page.words]
    for n in range(sideways):  # read from the bottom up, one above the other
        y = 1.6 - 0.1 * n
        page.words[f"m{n}"] = "REF123"
        boxes.append((f"m{n}", [0.2, y, 0.2, y - 1.5, 0.32, y - 1.5, 0.32, y]))
    page.layout = result_rows.Layout(boxes)
    for name, figure, unit in TABLE:
        assert page.check([figure], name=name, unit=unit) == result_rows.Checked()
    assert page.check(["2.6", "mU/L"], name="Cholesterol").doubt == result_rows.OTHER_ROW


def test_a_name_over_two_lines_or_a_unit_in_the_heading_is_marked_but_kept() -> None:
    page = Page([("", "Result mmol/L"), ("Serum non-HDL", ""), ("cholesterol", "3.1"), ("Sodium", "140")])
    kept = result_rows.Checked(result_rows.OTHER_ROW)
    assert page.check(["3.1"], name="Serum non-HDL cholesterol") == kept
    assert page.check(["3.1"], name="cholesterol", unit="mmol/L") == kept


def test_a_name_with_a_number_in_it_is_not_taken_for_a_figure() -> None:
    page = Page([("Free T4", "14", "pmol/L"), ("Vitamin B12", "", "")])
    assert page.check(["Vitamin", "B12"], name="Vitamin B12").doubt == result_rows.NO_VALUE
    assert page.check(["14", "pmol/L"], name="Free T4") == result_rows.Checked()


def test_a_finding_in_words_may_run_over_lines_but_its_name_must_be_beside_it() -> None:
    page = Page([("Culture", "No growth"), ("", "after incubation"), ("Microscopy", "Normal")])
    ids = page.ids("No", "growth", "after", "incubation")
    r = fields_of()
    value = "No growth after incubation"
    ok = result_rows.check_result(r, {r.test: "Culture"}, value, ids, page.words, page.layout)
    assert ok == result_rows.Checked()
    other = result_rows.check_result(r, {r.test: "Microscopy"}, value, ids, page.words, page.layout)
    assert other == result_rows.Checked(result_rows.OTHER_ROW), "the name stays, and the expert checks it"


def test_a_range_or_flag_from_another_row_is_left_out_and_marked() -> None:
    page = Page([("TSH", "2.6", "mU/L", "0.4-4.0"), ("Cholesterol", "7.9", "mmol/L", "0-5.0", "High")])
    got = page.check(["2.6"], name="TSH", unit="mU/L", also={"reference_range": "0-5.0", "flag": "High"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"reference_range", "flag"}))
    own = page.check(["7.9"], name="Cholesterol", also={"reference_range": "0-5.0", "flag": "High"})
    assert own == result_rows.Checked()


@pytest.mark.parametrize(
    ("below", "also"),
    [
        ("Low", {"flag": "Low"}),
        ("(15-300)", {"reference_range": "(15-300)"}),
        ("15-300", {"reference_range": "15-300"}),
        ("(15 - 300) Low", {"flag": "Low"}),
        ("(15 - 300) Low", {"reference_range": "(15 - 300)", "flag": "Low"}),
        ("15 - 300 Low", {"flag": "Low"}),
    ],
)
@pytest.mark.parametrize("next_row", [("Sodium", "140", "mmol/L", "133-146"), ("Potassium", "4.1mmol/L", "3.5-5.3")])
def test_a_range_or_flag_under_its_own_figure_stays_and_raises_no_doubt(
    below: str, also: dict[str, str], next_row: tuple[str, ...]
) -> None:
    page = Page([("Ferritin", "8", "ug/L"), ("", below), next_row])
    assert page.check(["8"], name="Ferritin", unit="ug/L", also=also) == result_rows.Checked()


@pytest.mark.parametrize(
    ("rows", "also"),
    [
        ([("Potassium", "4.1mmol/L", "3.5-5.3")], {"reference_range": "3.5-5.3"}),
        ([("Potassium", "4.1mmol/L"), ("", "(3.5-5.3)")], {"reference_range": "(3.5-5.3)"}),
        ([("Cholesterol", "7.9mmol/L", "High")], {"flag": "High"}),
        ([("Cholesterol", "7.9H")], {"flag": "H"}),
        ([("Cholesterol", "7.9mmol/L"), ("", "High")], {"flag": "High"}),
        ([("Platelets", "123456", "Low")], {"flag": "Low"}),
        ([("Potassium", "", "3.5-5.3")], {"reference_range": "3.5-5.3"}),
        ([("High", "sensitivity troponin", "<3", "ng/L")], {"flag": "High"}),
        ([("High", "sensitivity CRP", "<5")], {"flag": "High", "reference_range": "<5"}),
        ([("H", "pylori", "Negative")], {"flag": "H"}),
        ([("-", "Urate", "<0.1", "Low")], {"flag": "Low"}),
        ([("%", "saturation", "<10", "Low")], {"flag": "Low"}),
    ],
)
def test_a_range_or_flag_of_the_next_result_is_never_stored_and_the_result_is_marked(
    rows: list[tuple[str, ...]], also: dict[str, str]
) -> None:
    page = Page([("Ferritin", "8", "ug/L"), *rows])
    got = page.check(["8"], name="Ferritin", unit="ug/L", also=also)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))


@pytest.mark.parametrize("figure", ["4.8mmol/L", "7.9H", "123456", "45%", "<0.1"])
def test_a_name_on_the_row_of_a_figure_with_its_unit_attached_is_not_stored(figure: str) -> None:
    got = Page([("Ferritin", "8", "ug/L"), ("Cholesterol", figure)]).check(["8"], name="Cholesterol")
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"test"}))


@pytest.mark.parametrize("beside", ["12/03/2019", "R19-332223", "2100871", "3.", "2019"])
def test_a_date_or_a_code_beside_the_name_is_not_a_figure(beside: str) -> None:
    page = Page([(beside, "Ferritin"), ("", "8", "ug/L")])
    r = fields_of()
    got = result_rows.check_result(
        r, {r.test: "Ferritin"}, "8 ug/L", page.ids("8", "ug/L"), page.words, page.layout, page.ids(beside)
    )
    assert got == result_rows.Checked(result_rows.OTHER_ROW), "the name on the line above is kept, and marked"


@pytest.mark.parametrize("figure", ["Positive", ""])
def test_a_finding_in_words_is_compared_where_the_value_stands(figure: str) -> None:
    page = Page([("Culture", "Negative"), ("Serology", "Positive")], by_column=True)
    assert page.check(["Negative", "Positive"], name="Culture", figure=figure).doubt == result_rows.OTHER_ROW


@pytest.mark.parametrize("unit", ["10^9/L", "10*9/L", "x10^9/L", "%", "g/dL"])
def test_a_unit_alone_is_not_a_figure(unit: str) -> None:
    page = Page([("Platelets", unit), ("Neutrophils", "4.1", unit)])
    assert page.check(["Platelets", unit], name="Platelets").doubt == result_rows.NO_VALUE
    assert page.check(["4.1"], name="Neutrophils", unit=unit) == result_rows.Checked()


def test_on_a_typed_out_page_the_name_must_stand_right_before_the_figure() -> None:
    page = Page(TABLE)
    page.layout = result_rows.Layout((w, (0.0,) * 8) for w in page.words)
    assert page.check(["4.8", "mmol/L"], name="Cholesterol") == result_rows.Checked()
    assert page.check(["4.8"], name="Cholesterol", unit="mmol/L") == result_rows.Checked()
    assert page.check(["4.8", "mmol/L"], name="TSH").doubt == result_rows.OTHER_ROW


def test_on_a_typed_out_page_a_range_must_follow_the_figure() -> None:
    page = Page([("Potassium", "4.1", "mmol/L", "3.5-5.3"), ("Ferritin", "8", "ug/L", "(15-300)", "Low")])
    page.layout = result_rows.Layout((w, (0.0,) * 8) for w in page.words)
    also = {"reference_range": "(15-300)", "flag": "Low"}
    assert page.check(["8", "ug/L"], name="Ferritin", unit="ug/L", also=also) == result_rows.Checked()
    other = page.check(["8", "ug/L"], name="Ferritin", unit="ug/L", also={"reference_range": "3.5-5.3"})
    assert other == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"reference_range"}))


def typed(text: str) -> Page:
    """A page the expert typed out, as `words.typed` stores it: words in order, with no place on the picture."""
    page = Page([])
    page.words = {w.id: w.text for w in typed_words(text).words}
    page.layout = result_rows.Layout((w.id, w.polygon) for w in typed_words(text).words)
    return page


@pytest.mark.parametrize(
    ("following", "also"),
    [
        ("Potassium 4.1mmol/L 3.5-5.3", {"reference_range": "3.5-5.3"}),
        ("Cholesterol 7.9 High", {"flag": "High"}),
        ("High sensitivity CRP <5", {"flag": "High"}),
        ("3.5-5.3 Potassium 4.1", {"reference_range": "3.5-5.3"}),
        ("Cholesterol/HDL <5", {"reference_range": "<5"}),
        ("Urine albumin/creatinine <3.0 High", {"reference_range": "<3.0", "flag": "High"}),
        ("Troponin ng/L High 0-14 22", {"flag": "High"}),
        ("3.5-5.3 High sensitivity CRP <5", {"reference_range": "3.5-5.3", "flag": "High"}),
        ("15-300 Potassium 4.1 mmol/L", {"reference_range": "15-300"}),  # its own, but the words cannot show it
        ("Low Potassium 4.1 mmol/L", {"flag": "Low"}),  # the same
        ("(15 - 300) Low Potassium 4.1 mmol/L", {"reference_range": "15 - 300", "flag": "Low"}),  # the same
    ],
)
@pytest.mark.parametrize("cited", [["Ferritin", "8", "ug/L"], ["8", "ug/L"], ["8"]])
def test_on_a_typed_out_page_a_range_or_flag_that_may_be_the_next_results_is_left_out_and_marked(
    following: str, also: dict[str, str], cited: list[str]
) -> None:
    """The lines are not kept, so whatever stands right before another result's name may be that result's."""
    got = typed(f"Ferritin 8 ug/L {following}").check(cited, name="Ferritin", unit="ug/L", also=also)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))


@pytest.mark.parametrize("notes", ["(15 - 300) Low", "Low (15 - 300)", "(15 - 300), Low", "(15 - 300 ug/L) Low"])
@pytest.mark.parametrize("cited", [["Ferritin", "8", "ug/L"], ["8", "ug/L"], ["8"]])
def test_on_a_typed_out_page_a_range_and_flag_after_the_last_result_stay(notes: str, cited: list[str]) -> None:
    page = typed(f"Potassium 4.1 mmol/L 3.5-5.3 Ferritin 8 ug/L {notes}")
    also = {"flag": "Low", "reference_range": "15 - 300"}
    assert page.check(cited, name="Ferritin", unit="ug/L", also=also) == result_rows.Checked()


def test_on_a_typed_out_page_a_flag_between_the_figure_and_a_range_is_this_ones() -> None:
    page = typed("Ferritin 8 ug/L Low 15-300 Potassium 4.1 mmol/L")
    assert page.check(["8"], name="Ferritin", unit="ug/L", also={"flag": "Low"}) == result_rows.Checked()


def test_on_a_typed_out_page_a_citation_that_starts_before_the_name_does_not_bring_a_range_or_flag() -> None:
    for before, also in (("3.5-5.3", {"reference_range": "3.5-5.3"}), ("High", {"flag": "High"})):
        page = typed(f"Potassium 4.1 {before} Ferritin 8 ug/L")
        for figure in ("8", ""):
            got = page.check([before, "Ferritin", "8", "ug/L"], name="Ferritin", figure=figure, unit="ug/L", also=also)
            assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))


@pytest.mark.parametrize("make", [lambda rows: Page(rows), lambda rows: typed(" ".join(" ".join(r) for r in rows))])
@pytest.mark.parametrize(
    ("rows", "cited", "name", "unit", "flag"),
    [
        ([("Potassium", "4.1", "mmol/L"), ("Sodium", "128", "mmol/L", "L")], "4.1", "Potassium", "mmol/L", "L"),
        ([("High sensitivity troponin", "3")], "3", "High sensitivity troponin", "", "High"),
        ([("High sensitivity troponin", "3")], "3", "troponin", "", "High"),
        ([("High sensitivity troponin", "3")], "3", "sensitivity troponin", "", "High"),
        ([("Troponin", "High sensitivity", "3")], "3", "Troponin", "", "High"),
        ([("Urine", "3", "L")], "3", "Urine", "L", "L"),
        ([("Urine", "3L")], "3L", "Urine", "L", "L"),
        ([("FEV1", "2.8", "L", "2.5-4.0", "L")], "2.8", "FEV1", "L", "L"),
        ([("Potassium", "4.1", "mmol / L", "3.5-5.3", "mmol / L")], "4.1", "Potassium", "mmol/L", "L"),
        ([("Potassium", "4.1", "mmol / L")], "4.1", "Potassium", "", "L"),
        ([("Troponin", "3", "ng/L", "(High sensitivity)")], "3", "Troponin", "ng/L", "High"),
    ],
)
def test_a_flag_that_is_only_part_of_the_name_or_the_unit_is_no_flag(
    make: Callable[[Sequence[Sequence[str]]], Page],
    rows: list[tuple[str, ...]], cited: str, name: str, unit: str, flag: str,
) -> None:  # fmt: skip
    got = make(rows).check([cited], name=name, unit=unit, also={"flag": flag})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


@pytest.mark.parametrize("make", [lambda rows: Page(rows), lambda rows: typed(" ".join(" ".join(r) for r in rows))])
@pytest.mark.parametrize(
    ("row", "flag"),
    [
        (("Sodium", "128", "mmol/L", "L"), "L"),
        (("Sodium", "L", "128", "mmol/L"), "L"),
        (("Sodium", "128", "(L)", "mmol/L"), "L"),
        (("Sodium", "128L", "mmol/L"), "L"),
        (("Sodium", "128", "mmol/L", "Below low limit"), "Below low limit"),
    ],
)
def test_a_flag_printed_as_a_mark_of_its_own_stays(
    make: Callable[[Sequence[Sequence[str]]], Page], row: tuple[str, ...], flag: str
) -> None:
    page = make([row])
    printed = list(page.words.values())
    cited = printed[: next(n for n, t in enumerate(printed) if t.startswith("128")) + 1]  # the name to the figure
    assert page.check(cited, name="Sodium", unit="mmol/L", also={"flag": flag}) == result_rows.Checked()


def test_a_range_beside_a_flag_that_was_not_picked_out_is_left_out_and_marked() -> None:
    """The choice on record: "Low" could open the next result's name, so the line under the figure is not trusted."""
    page = Page([("Ferritin", "8", "ug/L"), ("", "(15 - 300) Low")])
    got = page.check(["8"], name="Ferritin", unit="ug/L", also={"reference_range": "15 - 300"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"reference_range"}))


def test_on_a_typed_out_page_the_next_results_name_is_not_this_ones() -> None:
    got = typed("Ferritin 8 ug/L Potassium 4.1 mmol/L").check(["8", "ug/L"], name="Potassium", unit="ug/L")
    assert got.doubt == result_rows.OTHER_ROW


def test_a_flag_far_down_the_page_or_nearer_the_next_row_is_not_this_ones() -> None:
    blank = [("",)] * 10
    far = Page([("Ferritin", "8", "ug/L"), *blank, ("", "High")])
    assert far.check(["8"], name="Ferritin", also={"flag": "High"}).leave_out == {"flag"}
    for between in ([("",)], []):  # nearer to the cholesterol, or midway: it has no other range, so it may be its own
        rows = [("Ferritin", "8", "ug/L"), *between, ("", "<5.0"), ("Cholesterol", "7.9"), ("", "desirable")]
        got = Page(rows).check(["8"], name="Ferritin", also={"reference_range": "<5.0"})
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"reference_range"}))
    listed = Page([("Ferritin", "8"), ("", "15-300"), ("Cholesterol", "7.9"), ("", "0-5.0"), ("Reported", "by")])
    for name, figure, its in (("Ferritin", "8", "15-300"), ("Cholesterol", "7.9", "0-5.0")):
        assert listed.check([figure], name=name, also={"reference_range": its}) == result_rows.Checked()


def test_words_in_brackets_under_a_figure_are_not_a_range() -> None:
    page = Page([("Ferritin", "8", "ug/L"), ("", "(Urate) Low")])
    assert page.check(["8"], name="Ferritin", also={"flag": "Low"}).leave_out == {"flag"}


def test_a_finding_in_words_and_a_name_with_no_value_do_not_keep_another_rows_range_or_flag() -> None:
    page = Page([("Protein", "Trace"), ("Cholesterol", "7.9", "High", "0-5")])
    also = {"flag": "High", "reference_range": "0-5"}
    got = page.check(["Trace"], name="Protein", also=also)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))
    empty = Page([("Protein",), ("Cholesterol", "7.9", "High", "0-5")]).check(["Protein"], name="Protein", also=also)
    assert empty == result_rows.Checked(result_rows.NO_VALUE, frozenset(also))


@pytest.mark.parametrize(
    ("before", "name", "also"),
    [
        ("Potassium 4.1 mmol/L 3.5-5.3", "Ferritin", {"reference_range": "3.5-5.3"}),
        ("Cholesterol 7.9 High", "Ferritin", {"flag": "High"}),
        ("Cholesterol 7.9 0-5 High", "Serum ferritin", {"reference_range": "0-5", "flag": "High"}),
    ],
)
@pytest.mark.parametrize("words_in_front", [0, 1, 2])
def test_on_a_typed_out_page_the_result_before_keeps_its_own_range_and_flag(
    before: str, name: str, also: dict[str, str], words_in_front: int
) -> None:
    cited = [*name.split()[-words_in_front or 9 :], "8", "ug/L"]  # the figure, and none, one or both words of the name
    got = typed(f"{before} {name} 8 ug/L").check(cited, name=name, unit="ug/L", also=also)
    assert got.doubt == result_rows.OTHER_ROW and set(also) <= got.leave_out


def test_a_flag_column_before_the_figure_may_have_a_date_the_unit_or_the_range_in_between() -> None:
    rows = (
        ("Potassium", "mmol/L", "H", "7.9", "3.5 to 5.3"),
        ("Potassium", "12 Mar 2019", "H", "7.9", "mmol/L", "3.5 to 5.3"),
        ("Potassium", "3.5 to 5.3", "H", "7.9", "mmol/L"),
    )
    for row in rows:
        page, r = Page([row]), fields_of()
        fields = {str(r.test): "Potassium", str(r.unit): "mmol/L", str(r.flag): "H"}
        fields[str(r.reference_range)] = "3.5 to 5.3"
        dated = [w for w, t in page.words.items() if t in ("12", "Mar", "2019")]
        got = result_rows.check_result(r, fields, "7.9", page.ids("7.9"), page.words, page.layout, dated)
        assert got == result_rows.Checked()


@pytest.mark.parametrize(
    ("text", "cited", "name", "unit", "also"),
    [
        ("Ferritin 8ug/L Cholesterol/HDL <5", ["Ferritin", "8ug/L"], "Ferritin", "ug/L", {"reference_range": "<5"}),
        ("Ferritin 8ug/L Cholesterol/HDL High", ["Ferritin", "8ug/L"], "Ferritin", "ug/L", {"flag": "High"}),
        ("HbA1c 45% Cholesterol/HDL <5", ["HbA1c", "45%"], "HbA1c", "%", {"reference_range": "<5"}),
        (
            "INR 2.5 Albumin/creatinine <3.0 High", ["INR", "2.5"], "INR", "",
            {"reference_range": "<3.0", "flag": "High"},
        ),
    ],
)  # fmt: skip
def test_on_a_typed_out_page_a_name_shaped_like_a_unit_is_the_next_results(
    text: str, cited: list[str], name: str, unit: str, also: dict[str, str]
) -> None:
    got = typed(text).check(cited, name=name, unit=unit, also=also)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))


@pytest.mark.parametrize(("note", "flag"), [("(Low 15-300)", "Low"), ("(L, 15-300)", "L")])
def test_a_flag_in_the_brackets_of_a_range_stays(note: str, flag: str) -> None:
    page = Page([("Ferritin", "8", "ug/L", note)])
    assert page.check(["8"], name="Ferritin", unit="ug/L", also={"flag": flag}) == result_rows.Checked()


def test_a_typed_out_flag_in_front_of_a_figure_cited_alone_is_left_out_and_marked() -> None:
    got = typed("Sodium L 128 mmol/L").check(["128"], name="Sodium", unit="mmol/L", also={"flag": "L"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


@pytest.mark.parametrize("filler", ["word", "Low", "ug/L", "-"])
def test_a_long_citation_takes_a_few_looks_at_each_word(filler: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """It runs in the worker, between other jobs. Steps are counted, not seconds."""
    looked = 0
    atoms = provenance.atoms

    def counted(text: str) -> list[str]:
        nonlocal looked
        looked += len(text.split()) or 1
        return atoms(text)

    page = typed(" ".join(["Ferritin", *[filler] * 400, "8 ug/L Low"]))
    r = fields_of()
    fields = {str(r.test): "Ferritin", str(r.unit): "ug/L", str(r.flag): "Low"}
    monkeypatch.setattr(provenance, "atoms", counted)
    result_rows.check_result(r, fields, " ".join(page.words.values()), list(page.words), page.words, page.layout)
    assert looked < 400 * len(page.words)


SIDE_BY_SIDE = [("TSH", "2.6", "mU/L", "0.3-4.2", "Cholesterol", "7.9", "mmol/L", "High")]


@pytest.mark.parametrize(
    ("figure", "name", "unit", "also", "left_out"),
    [
        ("2.6", "TSH", "mU/L", {"reference_range": "0.3-4.2"}, {"reference_range"}),  # it could open the next one
        ("7.9", "Cholesterol", "mmol/L", {"flag": "High"}, set()),
        ("2.6", "Cholesterol", "mU/L", {}, {"test"}),
        ("7.9", "TSH", "mmol/L", {}, {"test"}),
        ("2.6", "TSH", "mmol/L", {}, {"unit"}),
        ("2.6", "TSH", "mU/L", {"flag": "High"}, {"flag"}),
        ("7.9", "Cholesterol", "mmol/L", {"reference_range": "0.3-4.2"}, {"reference_range"}),
    ],
)
def test_of_two_results_side_by_side_each_keeps_only_what_is_its_own(
    figure: str, name: str, unit: str, also: dict[str, str], left_out: set[str]
) -> None:
    got = Page(SIDE_BY_SIDE).check([figure], name=name, unit=unit, also=also)
    fields = fields_of()
    named = {"test": fields.test, "unit": fields.unit}
    doubt = result_rows.OTHER_ROW if left_out else None
    assert got == result_rows.Checked(doubt, frozenset(str(named.get(f, f)) for f in left_out))


def test_a_finding_in_words_beside_a_result_with_a_figure_is_marked() -> None:
    page = Page([("Protein", "Trace", "Cholesterol", "7.9", "High")])
    got = page.check(["Trace"], name="Protein", also={"flag": "High"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


@pytest.mark.parametrize(
    "row",
    [
        ("Sodium", "140", "138", "139", "mmol/L"),  # earlier results
        ("Biochemistry", "Sodium", "140", "mmol/L", "133 - 146"),
        ("Sodium", "140", "mmol/L", "(14.0 g/L)"),  # in a second unit
        ("Sodium:", "140", "mmol/L", "Final"),
    ],
)
def test_other_columns_of_one_result_raise_no_doubt(row: tuple[str, ...]) -> None:
    assert Page([row]).check(["140"], name="Sodium", unit="mmol/L") == result_rows.Checked()


@pytest.mark.parametrize("make", [lambda text: Page([(text, "", "4.8", "mmol/L")]), lambda text: typed(text + " 4.8")])
@pytest.mark.parametrize(
    ("text", "given", "whole"),
    [
        ("HDL cholesterol", "cholesterol", False),
        ("Cholesterol ratio", "Cholesterol", False),
        ("HDL-cholesterol", "cholesterol", False),
        ("HDL cholesterol", "HDL cholesterol", True),
        ("Lipids: cholesterol", "cholesterol", True),
    ],
)
def test_a_name_that_is_only_part_of_the_printed_name_is_marked(
    make: Callable[[str], Page], text: str, given: str, whole: bool
) -> None:
    page = make(text)
    cited = [*text.split(), "4.8"] if not page.boxes else ["4.8"]
    assert page.check(cited, name=given, figure="4.8").doubt == (None if whole else result_rows.OTHER_ROW)


@pytest.mark.parametrize("make", [lambda text: Page([tuple(text.split())]), lambda text: typed(text)])
@pytest.mark.parametrize(
    ("text", "flag", "kept"),
    [
        ("Volume 3 L", "L", False),  # litres, or low
        ("Volume 3L", "L", False),
        ("INR 3 High", "High", True),
        ("HbA1c 3 High >5.3", "High", False),  # what the limit is, or what the result is
        ("HbA1c 3 High 4.0-5.3", "High", True),
    ],
)
def test_a_flag_that_may_be_a_unit_or_may_name_a_limit_is_left_out_and_marked(
    make: Callable[[str], Page], text: str, flag: str, kept: bool
) -> None:
    page = make(text)
    got = page.check(text.split()[:2], name=text.split()[0], also={"flag": flag})
    assert got == (result_rows.Checked() if kept else result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"})))


@pytest.mark.parametrize("unit", ["ug/L", ""])
def test_a_typed_out_citation_that_runs_into_the_next_name_is_marked(unit: str) -> None:
    text = f"Ferritin 8 {unit} Cholesterol/HDL <5".replace("  ", " ")
    also = {"reference_range": "<5"}
    got = typed(text).check(text.split()[:-1], name="Ferritin", unit=unit, figure="8", also=also)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))
    for cited in (["Ferritin", "8", "Potassium"], ["8", "Potassium"]):
        got = typed("Ferritin 8 Potassium").check(cited, name="Potassium", figure="8")
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({fields_of().test}))


@pytest.mark.parametrize(
    "beside",
    [
        ("Cholesterol/HDL", "4.1"),
        ("Chol", "7.9*"),
        ("Chol", "*7.9"),
        ("Chol", "(7.9)"),
        ("Platelets", "1,250,000"),
        ("BP", "120/80"),
        ("Chol:7.9",),
        ("B12", "1950"),
    ],
)
def test_another_result_on_the_row_is_seen_however_it_is_printed(beside: tuple[str, ...]) -> None:
    page = Page([("TSH", "2.6", "mU/L", *beside, "High")])
    got = page.check(["2.6"], name="TSH", unit="mU/L", also={"flag": "High"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


@pytest.mark.parametrize("make", [lambda text: Page([(text, "", "1.8")]), lambda text: typed(text + " 1.8")])
@pytest.mark.parametrize(
    ("text", "given"),
    [
        ("Cholesterol, HDL", "Cholesterol"),
        ("Cholesterol - HDL", "Cholesterol"),
        ("Cholesterol: HDL", "Cholesterol"),
        ("HDL - cholesterol", "cholesterol"),
        ("(HDL) cholesterol", "cholesterol"),
        ("Non-HDL cholesterol", "HDL cholesterol"),
    ],
)
def test_part_of_a_name_is_marked_whatever_joins_it_to_the_rest(
    make: Callable[[str], Page], text: str, given: str
) -> None:
    assert make(text).check(["1.8"], name=given).doubt == result_rows.OTHER_ROW


@pytest.mark.parametrize(
    ("name", "unit", "left_out"),
    [("Ferritin", "ug/L", set()), ("Ferritin", "mmol/L", {"unit"}), ("Potassium", "mmol/L", {"unit", "test"})],
)
def test_a_typed_out_citation_of_two_results_takes_only_what_is_beside_the_figure(
    name: str, unit: str, left_out: set[str]
) -> None:
    text = "Ferritin 8 ug/L Potassium 4.1 mmol/L"
    got = typed(text).check(text.split(), name=name, unit=unit, figure="8")
    assert got == result_rows.Checked(result_rows.OTHER_ROW if left_out else None, frozenset(left_out))


@pytest.mark.parametrize("notes", ["High - >5.3", "High = >5.3", "High ( >5.3 )", "High mmol/L >5.3", ">5.3 High"])
def test_a_flag_beside_a_limit_is_left_out_whatever_is_between(notes: str) -> None:
    unit = "mmol/L" if "mmol/L" in notes else ""
    got = Page([("Glucose", "7.9", notes)]).check(["7.9"], name="Glucose", unit=unit, also={"flag": "High"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


@pytest.mark.parametrize("value", ["3 * L", "3 - L"])
def test_a_short_flag_with_no_unit_is_left_out_whatever_is_between(value: str) -> None:
    got = Page([("Volume", value)]).check(["3"], name="Volume", also={"flag": "L"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


def test_a_name_printed_after_the_figure_is_not_its_name() -> None:
    got = Page([("Ferritin", "8", "Protein", "Trace")]).check(["8"], name="Protein")
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"test"}))


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also"),
    [
        (("Sodium", "138", "140"), "140", "Sodium", "", {}),
        (("HbA1c", "41 mmol/mol", "5.9 %"), "5.9", "HbA1c", "%", {}),
        (("HbA1c", "41 mmol/mol", "5.9 %"), "41", "HbA1c", "mmol/mol", {}),
        (("Sodium", "140", "mmol/L", "133 to 146", "H"), "140", "Sodium", "mmol/L",
         {"reference_range": "133 to 146", "flag": "H"}),
        (("CRP", "45", "mg/L", "<5"), "45", "CRP", "mg/L", {"reference_range": "<5"}),
        (("HbA1c", "5.9", "%", "41", "mmol/mol"), "5.9", "HbA1c", "%", {}),
        (("Neutrophils", "60", "%", "4.1", "10^9/L"), "60", "Neutrophils", "%", {}),
        (("eGFR", ">90", "mL/min", ">90"), ">90", "eGFR", "", {}),  # a unit, not picked out, and the range
        (("CRP", "<5", "mg/L"), "<5", "CRP", "mg/L", {}),
        (("Sodium", "140", "mmol/L", "133 - 146", "09:30"), "140", "Sodium", "mmol/L", {}),
    ],
)  # fmt: skip
def test_ordinary_rows_stay_clean(
    row: tuple[str, ...], figure: str, name: str, unit: str, also: dict[str, str]
) -> None:
    assert Page([row]).check([figure], name=name, unit=unit, also=also) == result_rows.Checked()


def test_a_ratio_after_a_result_with_no_unit_is_the_next_name() -> None:
    page = Page([("INR", "1.2", "Chol/HDL", "4.8", "High")])
    fields = fields_of()
    assert page.check(["4.8"], name="INR") == result_rows.Checked(result_rows.OTHER_ROW, frozenset({fields.test}))
    got = page.check(["1.2"], name="INR", also={"flag": "High"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({str(fields.flag)}))


@pytest.mark.parametrize(
    ("text", "given"),
    [
        ("CA 125", "CA"),
        ("Factor 8", "Factor"),
        ("Neutrophils %", "Neutrophils"),
        ("% Neutrophils", "Neutrophils"),
    ],
)
def test_a_number_or_a_percent_sign_beside_a_name_is_part_of_it(text: str, given: str) -> None:
    page = Page([(text, "30")])
    assert page.check(["30"], name=given).doubt == result_rows.OTHER_ROW
    assert page.check(["30"], name=text) == result_rows.Checked()


def test_a_short_flag_in_front_of_a_figure_with_no_unit_is_left_out() -> None:
    got = Page([("Volume", "L 3")]).check(["3"], name="Volume", also={"flag": "L"})
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"}))


def both_ways(row: str) -> list[Page]:
    """The row with each cell in a column of its own, and as one line of text."""
    return [Page([tuple(row.split("|"))]), Page([(row.replace("|", " "),)])]


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also", "left_out"),
    [
        ("CRP|45|mg/L|<5|Troponin|<5|ng/L|High", "45", "CRP", "mg/L",
         {"reference_range": "<5", "flag": "High"}, {"flag", "reference_range"}),
        ("CRP|45|mg/L|<5|Troponin|<5|ng/L|High", "45", "CRP", "ng/L", {"reference_range": "<5"},
         {"unit", "reference_range"}),
        ("Sodium|138|mmol/L|140|mmol/L|High", "138", "Sodium", "mmol/L", {"flag": "High"}, {"flag"}),
        ("Neutrophils|60|%|4.1|10^9/L|High", "60", "Neutrophils", "%", {"flag": "High"}, {"flag"}),
        ("Neutrophils|60|%|4.1|10^9/L|High", "60", "Neutrophils", "10^9/L", {}, {"unit"}),
        ("Sodium|138|H|140", "140", "Sodium", "", {"flag": "H"}, {"flag"}),
        ("CA 19-9|30|kU/L", "30", "CA", "kU/L", {}, set()),
        ("HDL. cholesterol|1.2", "1.2", "cholesterol", "", {}, set()),
        ("HDL; cholesterol|1.2", "1.2", "cholesterol", "", {}, set()),
        ("TSH|CRP|2.6|4.8", "2.6", "TSH", "", {}, set()),
        ("TSH|CRP|2.6|4.8", "2.6", "CRP", "", {}, set()),
        ("Ferritin|8|High sensitivity CRP|5", "8", "Ferritin", "", {"flag": "High"}, None),
    ],
)  # fmt: skip
def test_nothing_from_past_the_next_figure_or_name_is_kept_unmarked(
    row: str, figure: str, name: str, unit: str, also: dict[str, str], left_out: set[str] | None
) -> None:
    for page in both_ways(row)[1 if left_out is None else 0 :]:
        got = page.check([figure], name=name, unit=unit, also=also)
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(left_out or also)), row


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also"),
    [
        ("BP|120/80|Pulse|72|Temp|36.8", "120/80", "BP", "", {}),
        ("BP|120/80|Pulse|72|Temp|36.8", "72", "Pulse", "", {}),
        ("BP|120/80|Pulse|72|Temp|36.8", "36.8", "Temp", "", {}),
        ("Weight|72|kg|BMI|24.5|kg/m2", "72", "Weight", "kg", {}),
        ("Weight|72|kg|BMI|24.5|kg/m2", "24.5", "BMI", "kg/m2", {}),
        ("Hb|112|g/L|(L),|MCV|77|fL|(L),|Ferritin|9|ug/L|(L)", "77", "MCV", "fL", {"flag": "(L)"}),
        ("Hb|112|g/L|(L),|MCV|77|fL|(L),|Ferritin|9|ug/L|(L)", "9", "Ferritin", "ug/L", {"flag": "(L)"}),
        ("TSH|2.6|mU/L|0.3-4.2|Cholesterol|7.9|mmol/L|0-5.0", "2.6", "TSH", "mU/L", {"reference_range": "0.3-4.2"}),
        ("CA 19-9|30|kU/L", "30", "CA 19-9", "kU/L", {}),
        ("Sodium|140|138|139|mmol/L|133-146", "140", "Sodium", "mmol/L", {"reference_range": "133-146"}),
        ("Cholesterol|4.8|mmol/L|Lab: 4521", "4.8", "Cholesterol", "mmol/L", {}),
        ("Cholesterol|4.8|mmol/L|Page 3", "4.8", "Cholesterol", "mmol/L", {}),
        ("Sodium|140|mmol/L|133 to 146", "140", "Sodium", "mmol/L", {}),
        ("Sodium|140|mmol/L|Ref 133 146", "140", "Sodium", "mmol/L", {}),
    ],
)  # fmt: skip
def test_a_result_with_only_its_own_words_is_clean_whatever_shares_its_line(
    row: str, figure: str, name: str, unit: str, also: dict[str, str]
) -> None:
    for page in both_ways(row):  # the units and flags are those read for the page's results
        got = page.check([figure], name=name, unit=unit, also=also, units=["kg", "g/L", "fL"], flags=["(L)"])
        assert got == result_rows.Checked(), row


@pytest.mark.parametrize(
    ("row", "name", "also", "units", "left_out"),
    [
        ("Volume|3|L", "Volume", {"flag": "L"}, ["L"], {"flag"}),  # read as a unit elsewhere on the page
        ("INR|2.5|H|Final", "INR", {"flag": "H"}, [], {"flag"}),
        ("Weight 72 kg BMI|3", "BMI", {}, [], set()),  # nothing says "kg" is a unit: it may be part of the name
        ("Blood glucose (fasting)|3", "Blood glucose", {}, [], set()),
        ("Sodium|3|133 to 146|High", "Sodium", {"flag": "High"}, [], {"flag"}),
    ],
)
def test_the_documented_cost_what_cannot_be_told_apart_is_marked(
    row: str, name: str, also: dict[str, str], units: list[str], left_out: set[str]
) -> None:
    page = Page([tuple(row.split("|"))])
    got = page.check(["2.5" if "2.5" in row else "3"], name=name, also=also, units=units)
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(left_out))


def test_typed_out_with_no_unit_picked_out_the_range_and_flag_need_the_page_to_know_the_unit() -> None:
    """The words after the figure are only known to be a unit when a result of the page was read with it."""
    page = typed("Potassium 4.1 mmol/L 3.5-5.3 Ferritin 8 ug/L (15-300) Low")
    also = {"reference_range": "(15-300)", "flag": "Low"}
    assert page.check(["8", "ug/L"], name="Ferritin", also=also, units=["ug/L"]) == result_rows.Checked()
    alone = page.check(["8", "ug/L"], name="Ferritin", also=also)
    assert alone == result_rows.Checked(result_rows.OTHER_ROW, frozenset(also))


@pytest.mark.parametrize("notes", ["(15 - 300) Low", "Low (15 - 300)", "(15 - 300), Low", "(15 - 300 ug/L) Low"])
@pytest.mark.parametrize("cited", [["Ferritin", "8", "ug/L"], ["8", "ug/L"], ["8"]])
def test_typed_out_a_flag_word_right_before_the_name_may_be_part_of_it(notes: str, cited: list[str]) -> None:
    """ "High Ferritin": the potassium's flag, or the start of a longer name. The rest of the result is kept."""
    page = typed(f"Potassium 4.1 mmol/L 3.5-5.3 High Ferritin 8 ug/L {notes}")
    also = {"flag": "Low", "reference_range": "15 - 300"}
    assert page.check(cited, name="Ferritin", unit="ug/L", also=also) == result_rows.Checked(result_rows.OTHER_ROW)


@pytest.mark.parametrize("figure", ["140", "138", "141"])
@pytest.mark.parametrize(
    "row",
    [
        "Sodium|mmol/L|133-146|140|138|141",
        "Sodium (mmol/L)|133-146|140|138|141",
        "Sodium|133-146|140|138|141|mmol/L",
        "Sodium|mmol/L|140|138|141|133-146",
    ],
)
def test_a_unit_and_range_printed_before_or_after_the_columns_belong_to_every_column(row: str, figure: str) -> None:
    also = {"reference_range": "133-146"}
    for page in both_ways(row):
        assert page.check([figure], name="Sodium", unit="mmol/L", also=also) == result_rows.Checked(), row


@pytest.mark.parametrize(
    ("row", "unit", "also", "left_out"),
    [
        ("Sodium|H|140|138", "", {"flag": "H"}, {"flag"}),
        ("Sodium|mmol/L|H|140|138", "mmol/L", {"flag": "H"}, {"flag"}),
    ],
)
def test_a_flag_before_the_columns_does_not_belong_to_a_later_one(
    row: str, unit: str, also: dict[str, str], left_out: set[str]
) -> None:
    for page in both_ways(row):
        got = page.check(["138"], name=row.split("|")[0], unit=unit, also=also)
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset(left_out)), row


def test_a_unit_before_the_first_column_is_not_a_later_ones_when_another_unit_stands_between() -> None:
    for page in both_ways("Glucose|mg/dL|90|mmol/L|138"):
        got = page.check(["138"], name="Glucose", unit="mg/dL")
        assert got.doubt == result_rows.OTHER_ROW and "unit" in got.leave_out


@pytest.mark.parametrize(
    ("row", "figure", "name", "flag"),
    [
        ("Volume|3|L", "3", "Volume", "L"),
        ("Urine output|2|L|0.8 - 2.0", "2", "Urine output", "L"),
        ("INR|2.5|H", "2.5", "INR", "H"),  # the same shape, so it is marked too
        ("pH|7.35|L|7.35 - 7.45", "7.35", "pH", "L"),
        ("Haematocrit|0.35|L|0.37 - 0.47", "0.35", "Haematocrit", "L"),
    ],
)
def test_a_short_flag_with_no_unit_is_left_out_and_marked(row: str, figure: str, name: str, flag: str) -> None:
    for page in both_ways(row):
        got = page.check([figure], name=name, also={"flag": flag})
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"flag"})), row


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also", "left_out"),
    [
        # Columns printed before the names: what stands right before the next name is the next result's.
        ("H|Hb|180|g/L|L|Ferritin|9|ug/L", "180", "Hb", "g/L", {"flag": "L"}, "flag"),
        ("3.5-5.3|K|4.1|mmol/L|133-146|Na|140", "4.1", "K", "mmol/L", {"reference_range": "133-146"}, "range"),
        ("g/L|Hb|180|ug/L|Ferritin|9", "180", "Hb", "ug/L", {}, "unit"),
        ("H|3.5-5.3|K|5.9|mmol/L|L|133-146|Na|130", "5.9", "K", "mmol/L", {"flag": "L"}, "flag"),
        ("3.5-5.3|K|4.1|mmol/L|133-146|Na|140|2.0-7.5|WBC|9", "140", "Na", "", {"reference_range": "2.0-7.5"}, "range"),
        ("3.5-5.3|K|4.1|4.2|133-146|Na|140", "4.1", "K", "", {"reference_range": "133-146"}, "range"),
        ("10^9/L|WBC|12.1|g/L|Hb|128", "12.1", "WBC", "g/L", {}, "unit"),
        ("4.0-11.0|10^9/L|WBC|12.1|130-170|g/L|Hb|128", "12.1", "WBC", "g/L", {}, "unit"),
        ("4.0-11.0|10^9/L|WBC|12.1|130-170|g/L|Hb|128", "12.1", "WBC", "", {"reference_range": "130-170"}, "range"),
        ("<5|mg/L|CRP|45|130-170|g/L|Hb|128", "45", "CRP", "g/L", {}, "unit"),
        ("mg/L|<5|CRP|45|g/L|130-170|Hb|128", "45", "CRP", "g/L", {}, "unit"),
        ("mg/L|<5|CRP|45|mL/min|>60|eGFR|50", "45", "CRP", "mL/min", {}, "unit"),
        ("mg/L|<5|CRP|45|g/L|130-170|Hb|128|mL/min|>60|eGFR|50", "128", "Hb", "mL/min", {}, "unit"),
        ("mg/L|<5|CRP|45|mL/min|>60|eGFR|50", "45", "CRP", "", {"reference_range": ">60"}, "range"),
        ("mg/L|< 5|CRP|45|g/L|130-170|Hb|128", "45", "CRP", "g/L", {}, "unit"),
        ("mg/L|< 5|CRP|45|g/L|130-170|Hb|128|mL/min|> 60|eGFR|50", "128", "Hb", "mL/min", {}, "unit"),
        ("mmol/L|3.5 to 5.3|K|4.1|g/L|130 to 170|Hb|128", "4.1", "K", "g/L", {}, "unit"),
        ("mL/min|>60|eGFR|50|mmol/L|133-146|Na|140", "50", "eGFR", "mmol/L", {}, "unit"),
        ("mg/L|<5|CRP|45|g/L|130-170|Hb|128|mmol/L|133-146|Na|140", "128", "Hb", "mmol/L", {}, "unit"),
        ("<5|CRP|45|mg/L|(130-170)|Hb|128|g/L", "45", "CRP", "mg/L", {"reference_range": "(130-170)"}, "range"),
        # Nothing before the first name and nothing after the last figure: it cannot be told.
        ("K|4.1|133-146|mmol/L|Na|140", "4.1", "K", "mmol/L", {"reference_range": "133-146"}, "range"),
        ("CRP|45|mg/L|Low|60 to 90|eGFR|50", "45", "CRP", "mg/L", {"flag": "Low"}, "flag"),
        ("K|4.1|High|mmol/L|Na|150", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
        ("K|4.1|mmol/L|(133-146)|Na|140|mmol/L", "4.1", "K", "mmol/L", {"reference_range": "(133-146)"}, "range"),
        ("Hb|180|g/L|L|Ferritin|9|ug/L", "180", "Hb", "g/L", {"flag": "L"}, "flag"),
        ("K|4.1|mmol/L|133-146|Na|140", "4.1", "K", "mmol/L", {"reference_range": "133-146"}, "range"),
    ],
)  # fmt: skip
def test_what_stands_right_before_the_next_name_may_be_the_next_results(
    row: str, figure: str, name: str, unit: str, also: dict[str, str], left_out: str
) -> None:
    key = {"range": "reference_range"}.get(left_out, left_out)
    for page in both_ways(row):
        got = page.check([figure], name=name, unit=unit, also=also, units=["g/L", "10^9/L", "mg/L", "mmol/L"])
        assert got.doubt == result_rows.OTHER_ROW and key in got.leave_out, row


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also"),
    [
        ("Hb|180|g/L|H|Ferritin|9|ug/L|L", "180", "Hb", "g/L", {"flag": "H"}),
        ("K|4.1|mmol/L|3.5-5.3|Na|140|mmol/L|133-146", "4.1", "K", "mmol/L", {"reference_range": "3.5-5.3"}),
        ("Pulse|72|bpm|Temp|36.8", "72", "Pulse", "bpm", {}),
        ("Hb|180|g/L|130-170|CRP|45|mg/L|<5", "180", "Hb", "g/L", {"reference_range": "130-170"}),
        ("Hb|180|g/L|130-170|CRP|45|mg/L|< 5", "180", "Hb", "g/L", {"reference_range": "130-170"}),
        ("Hb|180|g/L|H|CRP|45|mg/L|H|<5", "180", "Hb", "g/L", {"flag": "H"}),
        ("TSH|2.6|0.3-4.2|mU/L|K|4.1|3.5-5.3|mmol/L", "2.6", "TSH", "mU/L", {"reference_range": "0.3-4.2"}),
        ("Biochemistry|Sodium|140|mmol/L|K|4.1|mmol/L", "140", "Sodium", "mmol/L", {}),
        ("Hb|180 g/L H|Ferritin|9|ug/L", "180", "Hb", "g/L", {"flag": "H"}),  # beside its figure, a gap before the name
    ],
)  # fmt: skip
def test_what_follows_the_last_figure_too_belongs_to_the_figure_before_it(
    row: str, figure: str, name: str, unit: str, also: dict[str, str]
) -> None:
    got = Page([tuple(row.split("|"))]).check([figure], name=name, unit=unit, also=also, flags=["H", "L"])
    assert got == result_rows.Checked(), row


def test_a_cell_before_the_name_that_no_result_was_read_with_may_be_a_unit() -> None:
    page = Page([("fL", "MCV", "77", "g/L", "Hb", "128")])
    got = page.check(["77"], name="MCV", unit="g/L", units=["g/L"])
    assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"unit"}))


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit"),
    [
        ("fL|80 to 100|MCV|77|g/L|130 to 170|Hb|180", "77", "MCV", "g/L"),
        ("seconds|<14|PT|12|mmol/L|133-146|Na|140", "12", "PT", "mmol/L"),
        ("seconds|< 14|PT|12|mmol/L|133-146|Na|140", "12", "PT", "mmol/L"),
    ],
)
def test_a_first_unit_that_was_not_read_and_its_range_are_columns_too(
    row: str, figure: str, name: str, unit: str
) -> None:
    for page in both_ways(row):
        got = page.check([figure], name=name, unit=unit, units=["g/L", "mmol/L"])
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"unit"}))


def test_a_result_that_is_a_limit_does_not_doubt_the_next_ones_unit_when_units_follow() -> None:
    for page in both_ways("CRP|<5|mg/L|K|4.1|mmol/L|Na|140|mmol/L"):
        got = page.check(["4.1"], name="K", unit="mmol/L", units=["mg/L", "mmol/L"])
        assert got == result_rows.Checked()


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also", "left_out"),
    [
        ("3.5-5.3|-|K|4.1|mmol/L|133-146|-|Na|140|mmol/L", "4.1", "K", "mmol/L", {"reference_range": "133-146"},
         "reference_range"),
        ("3.5-5.3|-|K|4.1|mmol/L|133-146|-|Na|haemolysed|mmol/L", "4.1", "K", "mmol/L",
         {"reference_range": "133-146"}, "reference_range"),
        ("K|4.1|mmol/L|High|-|Na|140", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
        ("H|Hb|180|g/L|L|*|Ferritin|pending", "180", "Hb", "g/L", {"flag": "L"}, "flag"),
        ("-|INR|2.4|mmol/L|Na|140", "2.4", "INR", "mmol/L", {}, "unit"),
        ("g/L|Hb|180|ug/L|-|Ferritin|9", "180", "Hb", "ug/L", {}, "unit"),
        ("K|4.1|mmol/L|High - sensitivity CRP|3", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
        ("K|4.1|mmol/L|High \u2013 sensitivity CRP|3", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
        ("K|4.1|mmol/L|High - sensitivity CRP|pending", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
        ("K|4.1|mmol/L|High, sensitivity CRP|3", "4.1", "K", "mmol/L", {"flag": "High"}, "flag"),
    ],
)  # fmt: skip
def test_a_mark_on_its_own_hides_neither_the_next_name_nor_its_columns(
    row: str, figure: str, name: str, unit: str, also: dict[str, str], left_out: str
) -> None:
    for page in both_ways(row):
        got = page.check([figure], name=name, unit=unit, also=also)
        assert got.doubt == result_rows.OTHER_ROW and left_out in got.leave_out, row


@pytest.mark.parametrize("flag", ["Low", "L", "Low.", "Low,", "Low|-"])
def test_a_flag_at_the_end_of_a_row_stays_whatever_mark_follows_it(flag: str) -> None:
    for page in both_ways(f"Hb|90|g/L|{flag}"):
        got = page.check(["90"], name="Hb", unit="g/L", also={"flag": flag.strip("|-.,")})
        assert got == result_rows.Checked()


def test_a_row_of_many_ranges_takes_a_few_looks_at_each_word(monkeypatch: pytest.MonkeyPatch) -> None:
    looked = 0
    atoms = provenance.atoms

    def counted(text: str) -> list[str]:
        nonlocal looked
        looked += len(text.split()) or 1
        return atoms(text)

    page = Page([("Ferritin", "8", *["1-2"] * 400, "Potassium", "4.1")])
    r = fields_of()
    monkeypatch.setattr(provenance, "atoms", counted)
    fields = {str(r.test): "Ferritin", str(r.reference_range): "1-2"}
    result_rows.check_result(r, fields, "8", page.ids("8"), page.words, page.layout)
    assert looked < 400 * len(page.words)


@pytest.mark.parametrize("front", ["", "3.5-5.3|"])
@pytest.mark.parametrize(
    ("rest", "flag"),
    [
        ("High sensitivity CRP|5|mg/L|High", "High"),
        ("Low density lipoprotein|1.2|mmol/L|Low", "Low"),
        ("High sensitivity CRP|pending", "High"),
    ],
)
def test_a_flag_word_that_runs_on_into_the_next_name_is_never_kept(front: str, rest: str, flag: str) -> None:
    for page in both_ways(f"{front}Potassium|4.1|mmol/L|{rest}"):
        got = page.check(["4.1"], name="Potassium", unit="mmol/L", also={"flag": flag}, flags=["High", "Low"])
        assert got.doubt == result_rows.OTHER_ROW and "flag" in got.leave_out


@pytest.mark.parametrize("value", ["haemolysed", "pending", "Not detected"])
@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also", "left_out"),
    [
        ("3.5-5.3|K|4.1|mmol/L|133-146|Na", "4.1", "K", "mmol/L", {"reference_range": "133-146"}, "reference_range"),
        ("H|Hb|180|g/L|L|Ferritin", "180", "Hb", "g/L", {"flag": "L"}, "flag"),
        ("g/L|Hb|180|ug/L|Ferritin", "180", "Hb", "ug/L", {}, "unit"),
    ],
)
def test_the_next_results_columns_are_not_this_ones_when_its_value_is_words(
    row: str, figure: str, name: str, unit: str, also: dict[str, str], left_out: str, value: str
) -> None:
    for page in both_ways(f"{row}|{value}"):
        got = page.check([figure], name=name, unit=unit, also=also)
        assert got.doubt == result_rows.OTHER_ROW and left_out in got.leave_out, row


@pytest.mark.parametrize("value", ["haemolysed", "pending", "Not detected"])
@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "also", "left_out"),
    [
        # The result before it, and the last of three, have words for a value.
        ("Na|?|mmol/L|133-146|K|4.1|mmol/L|3.5-5.3", "4.1", "K", "mmol/L", {"reference_range": "133-146"},
         "reference_range"),
        ("Hb|?|g/L|130-170|Ferritin|9|ug/L|15-300", "9", "Ferritin", "g/L", {}, "unit"),
        ("K|4.1|133-146|Na|140|<5|CRP|?", "4.1", "K", "", {"reference_range": "133-146"}, "reference_range"),
        ("g/L|130 to 170|Hb|180|bpm|60 to 100|Pulse|72|mg/L|< 5|CRP|?", "180", "Hb", "bpm", {}, "unit"),
    ],
)  # fmt: skip
def test_a_result_in_words_before_or_at_the_end_does_not_lend_its_columns(
    row: str, figure: str, name: str, unit: str, also: dict[str, str], left_out: str, value: str
) -> None:
    for page in both_ways(row.replace("?", value)):
        got = page.check([figure], name=name, unit=unit, also=also)
        assert got.doubt == result_rows.OTHER_ROW and left_out in got.leave_out, row


@pytest.mark.parametrize("comment", ["", "|Final", "|Above high reference limit"])
@pytest.mark.parametrize("front", ["", "Biochemistry|"])
def test_a_comment_after_a_result_raises_no_doubt(front: str, comment: str) -> None:
    also = {"reference_range": "3.5-5.3", "flag": "High"}
    page = Page([tuple(f"{front}Potassium|5.9|mmol/L|3.5-5.3|High{comment}".split("|"))])
    assert page.check(["5.9"], name="Potassium", unit="mmol/L", also=also) == result_rows.Checked()


CELLS = {
    "CRP": {"name": "CRP", "figure": "45", "unit": "mg/L", "range": "", "flag": "High"},
    "eGFR": {"name": "eGFR", "figure": "50", "unit": "mL/min", "range": "", "flag": "Low"},
}


@pytest.mark.parametrize(
    ("line", "ranges", "values", "empty"),
    [
        (False, ("<5", ">60"), ("45", "50"), ""),
        (True, ("<5", ">60"), ("45", "50"), ""),
        (False, ("< 5", "> 60"), ("45", "50"), ""),
        (True, ("0 - 5", "60 - 90"), ("45", "50"), ""),
        (False, ("0 to 5", "60 to 90"), ("45", "50"), ""),
        (False, ("<5", ">60"), ("45", "pending"), ""),
        (True, ("0-5", "60-90"), ("45", "Not detected"), ""),
        (False, ("<5", ">60"), ("pending", "50"), ""),
        (True, ("0-5", "60-90"), ("Not detected", "50"), ""),
        (False, ("<5", ">60"), ("45", "50"), "-"),
        (True, ("0-5", "60-90"), ("45", "50"), "-"),
        (False, ("0-5", "60-90"), ("45", "pending"), "*"),
    ],
)
def test_in_every_order_of_the_columns_the_other_results_cells_are_never_kept_unmarked(
    line: bool, ranges: tuple[str, str], values: tuple[str, str], empty: str
) -> None:
    """Every order with the name before the figure, with each result whole or without one cell."""
    r = fields_of()
    one, two = ({**cells, "range": says} for cells, says in zip(CELLS.values(), ranges, strict=True))
    one["figure"], two["figure"] = values  # figures, or words
    keys = {"unit": str(r.unit), "range": str(r.reference_range), "flag": str(r.flag)}
    kept = []
    for order in itertools.permutations(one):
        if order.index("name") > order.index("figure"):
            continue
        for missing in itertools.product(("", *keys), repeat=2):
            cells = [
                empty if k == gone else c[k]
                for c, gone in zip((one, two), missing, strict=True)
                for k in order
                if k != gone or empty
            ]
            page = Page([(" ".join(cells),)]) if line else Page([tuple(cells)])
            for its, other, gone in ((one, two, missing[1]), (two, one, missing[0])):
                for what in keys.keys() - {gone}:
                    # Not covered: nothing shows that units come first when the row starts with a name.
                    if what == "unit" and its is one and cells[0] == one["name"]:
                        continue
                    got = page.check(
                        its["figure"].split(), name=its["name"], also={keys[what]: other[what]},
                        units=[one["unit"], two["unit"]], flags=[one["flag"], two["flag"]],
                    )  # fmt: skip
                    if got.doubt is None:
                        kept.append(("|".join(cells), its["name"], other[what]))
    assert kept == []


@pytest.mark.parametrize("its_range", ["130 - 170", "130 to 170", "130-170"])
@pytest.mark.parametrize("empty", ["-", "\u2013"])
def test_a_dash_between_a_figure_and_its_range_does_not_make_the_figure_part_of_it(its_range: str, empty: str) -> None:
    also = {"reference_range": its_range}
    for page in both_ways(f"CRP|45|High|0-5|mg/L|Hb|128|{empty}|{its_range}|g/L"):
        got = page.check(["45"], name="CRP", unit="mg/L", also=also, units=["mg/L", "g/L"])
        assert got.doubt == result_rows.OTHER_ROW and "reference_range" in got.leave_out
    for page in both_ways(f"Hb|128|{empty}|{its_range}|g/L"):
        assert page.check(["128"], name="Hb", unit="g/L", also=also) == result_rows.Checked()


@pytest.mark.parametrize(
    ("row", "figure", "name", "its_range"),
    [
        ("CRP|45|High|0-5|mg/L|Hb|128|\u2013|130 to 170|g/L", "45", "CRP", "130 to 170"),
        ("\u2013|eGFR|50|Low|> 60|g/L|Hb|128|\u2013|130 - 170", "50", "eGFR", "130 - 170"),
        ("eGFR|-|Low|50|mL/min|CRP|-|-|45|-|Hb|130 - 170|-|128|g/L", "45", "CRP", "130 - 170"),
    ],
)
def test_a_dash_beside_a_figure_does_not_hide_the_figure_in_a_range(
    row: str, figure: str, name: str, its_range: str
) -> None:
    for page in both_ways(row):
        got = page.check(
            [figure], name=name, also={"reference_range": its_range},
            units=["mg/L", "g/L", "mL/min"], flags=["High", "Low"],
        )  # fmt: skip
        assert got == result_rows.Checked(result_rows.OTHER_ROW, frozenset({"reference_range"}))


@pytest.mark.parametrize("marks", ["[ ]", "( )", ", (", "- -", "\u2013", "[ ] -", "( - )"])
def test_marks_before_a_range_are_no_part_of_it(marks: str) -> None:
    for page in both_ways(f"K|4.1|mmol/L|{marks}|3.5-5.3"):
        got = page.check(["4.1"], name="K", unit="mmol/L", also={"reference_range": "3.5-5.3"})
        assert got == result_rows.Checked()


@pytest.mark.parametrize("its_range", ["( 3.5- 5.3 )", "( 3.5 -5.3 )", "[ 3.5 \u20135.3 ]", ", 3.5- 5.3"])
def test_a_range_split_over_words_in_brackets_stays_and_costs_no_result(its_range: str) -> None:
    for page in both_ways(f"K|4.1|mmol/L|{its_range}"):
        got = page.check(["4.1"], name="K", unit="mmol/L", also={"reference_range": its_range})
        assert got == result_rows.Checked()
    for page in both_ways(f"K|4.1|mmol/L|{its_range}|Na|140"):
        assert page.check(["140"], name="Na") == result_rows.Checked()


def test_a_check_that_fails_marks_the_result_and_leaves_its_notes_out(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The page's words are never in the log (rule 6): only the kind of fact and the kind of error."""

    def broken(*_: object) -> result_rows.Checked:
        raise ValueError("could not convert string to float: 'K 4.1'")

    monkeypatch.setattr(result_rows, "check_result", broken)
    page, r = Page([("K", "4.1", "mmol/L")]), fields_of()
    fields = {str(r.test): "K", str(r.unit): "mmol/L", str(r.flag): "High", str(r.reference_range): "3.5-5.3"}
    got = result_rows.check_or_mark(r, fields, "4.1", page.ids("4.1"), page.words, page.layout, (), (), ())
    assert got == result_rows.Checked(result_rows.NOT_CHECKED, frozenset(list(fields)[1:]))
    assert "ValueError" in caplog.text and r.fact_kind in caplog.text
    assert "4.1" not in caplog.text and "mmol" not in caplog.text


@pytest.mark.parametrize(
    ("row", "figure", "name", "unit", "its_range"),
    [
        ("K mmol/L 3.5 - 5.3 - 4.1 Hb g/L 130 - 170 - 180 CRP mg/L 0 - 5 - 9", "180", "Hb", "g/L", "0 - 5"),
        ("Na mmol/L 133 - 146 - 140 K mmol/L 3.5 - 5.3 - 5.9", "140", "Na", "mmol/L", "3.5 - 5.3"),
        ("Na mmol/L 133 - 146 - 140 K mmol/L 3.5 - 5.3 - 5.9", "5.9", "K", "mmol/L", "133 - 146"),
    ],
)
@pytest.mark.parametrize("dash", [" - ", "- ", " -", " \u2013", " \u2013 "])
def test_three_numbers_joined_by_dashes_on_a_line_do_not_show_whose_the_range_is(
    row: str, figure: str, name: str, unit: str, its_range: str, dash: str
) -> None:
    """The range's own dash may touch either of its numbers; the one before the figure is an empty cell."""
    low, high = its_range.split(" - ")
    row = re.sub(r"(\S+) - (\S+) - ", rf"\1{dash}\2 - ", row)
    got = Page([(row,)]).check([figure], name=name, unit=unit, also={"reference_range": f"{low}{dash}{high}"})
    assert got.doubt == result_rows.OTHER_ROW and "reference_range" in got.leave_out


def test_a_thousands_mark_does_not_make_a_range_fall() -> None:
    for page in both_ways("Hb|140|g/L|130 - 170|Ferritin|300|ug/L|50 - 1,000"):
        for figure, name, unit, its_range in (
            ("140", "Hb", "g/L", "130 - 170"),
            ("300", "Ferritin", "ug/L", "50 - 1,000"),
        ):
            got = page.check([figure], name=name, unit=unit, also={"reference_range": its_range})
            assert got == result_rows.Checked()


@pytest.mark.parametrize(
    ("said", "number"),
    [("0,125", 0.125), ("(0,125", 0.125), ("00,125", 0.125), ("3,5", 3.5), ("1.25", 1.25), ("1,000", 1000.0),
     ("12,500", 12500.0), ("1,000,000", 1000000.0), ("1,250.5", 1250.5), ("-", None), ("", None)],
)  # fmt: skip
def test_a_comma_after_a_nought_is_a_decimal_one(said: str, number: float | None) -> None:
    assert result_rows._number(said) == number


def test_a_range_from_a_decimal_comma_rises() -> None:
    for page in both_ways("Fer|0,5|mg/L|0,125 - 1,2|Na|140|mmol/L|133 - 146"):
        for figure, name, unit, its_range in (
            ("0,5", "Fer", "mg/L", "0,125 - 1,2"),
            ("140", "Na", "mmol/L", "133 - 146"),
        ):
            got = page.check([figure], name=name, unit=unit, also={"reference_range": its_range})
            assert got == result_rows.Checked()
    page = Page([("Fer", "0,125 - 1,2", "Raised", "140", "Plt", "Low", "1,250", "ng/L", "Bnp", "2,000")])
    got = page.check(["1,250"], name="Plt", unit="ng/L", units=["ng/L"], flags=["Raised", "Low"])
    assert got.doubt == result_rows.OTHER_ROW and "unit" in got.leave_out


def test_random_rows_never_raise_and_never_keep_another_results_note() -> None:
    """Two or three results in any order of columns, with cells missing or a bare mark, values in words, and ranges
    printed in many ways, in columns and on one line."""
    draw, r, kept = random.Random(459), fields_of(), []
    keys = {"unit": str(r.unit), "range": str(r.reference_range), "flag": str(r.flag)}
    ranges = [
        ("0-5", "60-90", "130-170"), ("0 - 5", "60 - 90", "130 - 170"), ("<5", ">60", "<170"), ("< 5", "> 60", "< 170"),
        ("0 to 5", "60 to 90", "130 to 170"), ("( 0- 5 )", "( 60- 90 )", "( 130- 170 )"),
        ("[0 -5]", "[60 -90]", "[130 -170]"),
        ("0- 5", "60- 90", "130- 170"),
        ("0 \u20135", "60 \u201390", "130 \u2013170"),
        ("(0 - 5)", "(60 - 90)", "(130 - 170)"),
    ]  # fmt: skip
    results = [("CRP", "45", "mg/L", "High"), ("eGFR", "50", "mL/min", "Low"), ("Hb", "128", "g/L", "Abnormal")]
    orders = [o for o in itertools.permutations(("name", "figure", *keys)) if o.index("name") < o.index("figure")]
    for _ in range(400):
        order, style = draw.choice(orders), draw.choice(ranges)
        empty = draw.choice(["", "-", "\u2013", "*", "( )", "[ ]", "--"])
        chosen = []
        for i in draw.sample(range(3), draw.choice([2, 3])):
            name, figure, unit, flag = results[i]
            words = draw.random() < 0.25
            cell = {"name": name, "figure": draw.choice(["pending", "Not detected"]) if words else figure}
            cell |= {"unit": unit, "range": style[i], "flag": flag}
            chosen.append({k: cell[k] if k not in keys or draw.random() > 0.25 else empty for k in order})
        cells = [c for one in chosen for c in one.values() if c]
        for page in (Page([tuple(cells)]), Page([(" ".join(cells),)])):
            for mine, its in enumerate(chosen):
                for theirs, other in enumerate(chosen):
                    for what in keys:
                        if mine == theirs or other[what] == empty:
                            continue
                        if what == "unit" and theirs == mine + 1 and cells[0] == chosen[0]["name"]:
                            continue  # not covered: units that come first on a row that starts with a name
                        got = page.check(
                            its["figure"].split(), name=its["name"], also={keys[what]: other[what]},
                            units=[x[2] for x in results], flags=[x[3] for x in results],
                        )  # fmt: skip
                        if got.doubt is None:
                            kept.append(("|".join(cells), its["name"], other[what]))
    assert kept == []


@pytest.mark.parametrize("its_range", ["133-146", "133\u2013146"])
def test_a_range_in_one_word_is_told_from_the_dash_beside_it(its_range: str) -> None:
    page = Page([(f"Na 140 - {its_range} mmol/L K 4.1 - 3.5-5.3 mmol/L",)])
    got = page.check(["140"], name="Na", unit="mmol/L", also={"reference_range": its_range})
    assert got == result_rows.Checked()
