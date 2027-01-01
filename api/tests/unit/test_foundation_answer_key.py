"""The answer key holds every fact the synthetic bundle prints.

A live reading is scored against `expected/`, so a fact printed but missing there counts a right
answer as wrong. What each kind of page must hold is written down in `evals/README.md`.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from tests.support.generator import generator_module
from tests.support.packs import REPO

EVAL = REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected"
# An appointments list where every appointment was attended: it prints no fact of any kind.
PAGES_WITHOUT_FACTS = {295, 296}
LETTER_SOURCES = {"hospital_letter", "discharge_summary"}
DAY = date(2024, 5, 1)


def pages() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((EVAL / "pages.json").read_text())
    return rows


def document(doc_id: str) -> list[dict[str, Any]]:
    found = [f for row in pages() if row["doc_id"] == doc_id for f in row["facts"]]
    assert found, f"no facts for {doc_id}"
    return found


def holds(facts: list[dict[str, Any]], kind: str, value: str, **fields: str) -> bool:
    return any(
        f["kind"] == kind and f["value"] == value and all(f["fields"].get(k) == v for k, v in fields.items())
        for f in facts
    )


def test_every_page_holds_a_fact_unless_it_is_listed_as_holding_none() -> None:
    bare = {r["page"] for r in pages() if not r["facts"] and not r["duplicate_of_page"]}
    assert bare == PAGES_WITHOUT_FACTS


def test_every_letter_holds_a_letter_fact() -> None:
    letters: dict[str, bool] = {}
    for row in pages():
        if row["source_type"] in LETTER_SOURCES and not row["duplicate_of_page"]:
            kinds = {f["kind"] for f in row["facts"]}
            letters[row["doc_id"]] = letters.get(row["doc_id"], False) or "letter" in kinds
    assert letters
    assert [doc for doc, held in letters.items() if not held] == []


def test_every_row_of_a_laboratory_report_is_a_result_and_none_twice() -> None:
    hospital, common = generator_module("hospital"), generator_module("common")
    planted = common.Fact("result", "9 ug/L", "Ferritin 9 ug/L", "2024-05-02", {"test": "Ferritin"}, "11")
    doc = hospital.lab_report(
        "x", collected=DAY, reported=date(2024, 5, 2), requester="R", lab_no="1",
        lines=[("MCV", "77", "fL", "80 - 100", "L"), ("Ferritin", "9", "ug/L", "13 - 150", "L")],
        facts=[planted],
    )  # fmt: skip
    facts = doc.pages[0].facts
    assert sorted((f.fields["test"], f.value, f.event_date) for f in facts) == [
        ("Ferritin", "9 ug/L", "2024-05-02"),
        ("MCV", "77 fL", "2024-05-02"),
    ]
    assert [f.planted for f in facts if f.fields["test"] == "Ferritin"] == ["11"]


@pytest.mark.parametrize(
    ("doc_id", "kind", "value", "fields"),
    [
        ("gpc-lab-ferritin-2024", "result", "77 fL", {"test": "MCV"}),
        ("gpc-lab-tft-2024", "result", "15.8 pmol/L", {"test": "Free T4"}),
        ("ng-ecg-2018", "result", "74 BPM", {"test": "Vent rate"}),
        ("ng-ecg-2018", "result", "376/410 ms", {"test": "QT/QTc"}),
        ("wv-preop-2024-10", "result", "109 g/L", {"test": "Hb"}),
        ("wv-discharge-2024-10", "prescription", "Enoxaparin 40mg", {}),
        ("em-discharge-2019", "prescription", "Paracetamol 500mg tablets", {}),
        ("gp-emis-brief-summary", "examination", "138/84 mmHg", {"finding": "Blood pressure"}),
        ("gp-emis-brief-summary", "examination", "61.8 kg", {"finding": "Body weight"}),
        ("p2-iron-infusion-2024", "result", "109 g/L", {"test": "Hb"}),
        ("p2-iron-infusion-2024", "examination", "60.9 kg", {"finding": "Weight"}),
        ("p2-chemo-rx-c1", "examination", "60.1 kg", {"finding": "Weight"}),
        ("rv-dietitian-2024", "examination", "59.4 kg", {"finding": "Weight"}),
        ("gpc-optician-2022", "examination", "R 23 L 22 mmHg", {"finding": "Intraocular pressures"}),
        ("gpc-insurance-report-2017", "examination", "132/80", {"finding": "Blood pressure"}),
    ],
)
def test_a_printed_value_is_in_the_key(doc_id: str, kind: str, value: str, fields: dict[str, str]) -> None:
    assert holds(document(doc_id), kind, value, **fields)


def test_every_reading_on_an_observation_chart_is_in_the_key() -> None:
    charts = [r for r in pages() if "-obs-" in r["doc_id"] and not r["duplicate_of_page"]]
    assert len(charts) >= 5
    for row in charts:
        readings = [f for f in row["facts"] if f["kind"] == "examination"]
        assert len(readings) == 9 * 6, f"page {row['page']}"


def test_a_referral_summary_holds_its_medicines_results_and_weights() -> None:
    found = [
        r["facts"] for r in pages()
        if any(f["quote"] == "Ferritin 9 ug/L" and f["event_date"] == "2024-02-14" for f in r["facts"])
        and any(f["kind"] == "prescription" and f["value"] == "Amlodipine 5mg tablets" for f in r["facts"])
    ]  # fmt: skip
    assert found
    for facts in found:
        assert holds(facts, "result", "112 g/L", test="Haemoglobin")
        assert holds(facts, "result", "77 fL", test="MCV")
        assert any(f["kind"] == "examination" for f in facts)


WORDS = [("a", "Hb"), ("b", "9"), ("c", "was"), ("d", "9"), ("e", "then"), ("f", "9")]


def cited(facts: list[dict[str, Any]], words: list[tuple[str, str]], struck: set[str]) -> list[list[str]]:
    recordings = generator_module("recordings")
    answer = recordings.t07b_output({"facts": facts}, words, {}, recordings.Stats(), None, struck=struck)
    return [f["word_ids"] for f in answer["facts"]]


def fact(value: str, quote: str) -> dict[str, Any]:
    return {"kind": "result", "value": value, "quote": quote}


def test_a_repeated_fact_cites_its_own_printing() -> None:
    assert cited([fact("9", "9"), fact("9", "9"), fact("9", "9")], WORDS, set()) == [["b"], ["d"], ["f"]]


def test_a_value_is_cited_where_its_quote_is_printed() -> None:
    assert cited([fact("9", "then 9")], WORDS, set()) == [["f"]]


def test_a_reading_is_cited_at_the_end_of_the_row_it_is_quoted_from() -> None:
    row = [("a", "Pulse"), ("b", "80"), ("c", "72"), ("d", "80")]
    readings = [fact("80", "Pulse 80"), fact("72", "Pulse 80 72"), fact("80", "Pulse 80 72 80")]
    assert cited(readings, row, set()) == [["b"], ["c"], ["d"]]


def test_a_crossed_out_printing_is_passed_over() -> None:
    assert cited([fact("9", "9")], WORDS, {"b"}) == [["d"]]


def test_the_offline_pages_do_not_move_when_facts_are_added() -> None:
    """Slice A's tests name these pages, so they are listed and not drawn from the key."""
    recordings = generator_module("recordings")
    manifest = json.loads((REPO / "api/tests/fixtures/ai/pipeline/manifest.json").read_text())
    assert set(recordings.OFFLINE_PAGES) <= {p["page"] for p in manifest["pages"]}
    assert recordings.OFFLINE_PAGES
