"""The planted focused-review bundles (decision 0048, point 10): every file is well formed, complete and invented.

These tests check the bundles themselves, not any search: the search harness is separate. Failures name row ids only.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema_rs
import pytest

from app.core.packs import PackLibrary, default_library
from tests.support.packs import FIXTURE_ROOT, LAUNCH, REPO

FOCUS = REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "focus"
SCHEMA = REPO / "evals" / "schema" / "focus_bundle.schema.json"
TWIN = REPO / "api" / "tests" / "fixtures" / "focus" / "zz_alpha_topic.json"

MAIN_TOPICS = {
    "colorectal_cancer",
    "sepsis",
    "opiate_dependence",
    "ischaemic_heart_disease",
    "cauda_equina",
    "pulmonary_embolism",
}
HARD_CASES = {
    "abnormal_result_no_comment",
    "drug_implies_issue",
    "missed_appointment",
    "relevant_negative",
    "misspelling",
    "abbreviation",
    "poor_scan",
    "old_outside_period",
    "mixed_page",
    "code_only",
    "different_wording",
    "family_or_past_history",
}
TOPIC_KEYS = [t["key"] for t in default_library().combine(*LAUNCH.codes).focus_topics()]
FILES = [*(FOCUS / f"{key}.json" for key in TOPIC_KEYS), TWIN]
every_bundle = pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)

# Invented on purpose, so that a name that is not one of these stands out.
PEOPLE = {"Testwell", "Exampleby", "Placeholder", "Samplewick"}
PLACES = {"Exampleton", "Samplewick", "Mockbridge"}
NAMED_PERSON = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Miss|Prof|Sister|Nurse)\.? ([A-Z][a-z]+)")
NAMED_PLACE = re.compile(
    r"\b([A-Z][a-z]+) (?:Hospital|Infirmary|Surgery|Practice|Medical Centre|Health Centre|Clinic)\b"
)
IDENTIFIERS = {
    "ten-digit health number": re.compile(r"\b\d{3}[ -]?\d{3}[ -]?\d{4}\b"),
    "telephone number": re.compile(r"(?:\+44|\b0)\s?\d(?:[ -]?\d){8,9}\b"),
    "postcode": re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b"),
    "national insurance number": re.compile(r"\b[A-Z]{2} ?\d{2} ?\d{2} ?\d{2} ?[A-D]\b"),
    "email address": re.compile(r"\S+@\S+"),
    "date of birth": re.compile(r"\b(?:dob|d\.o\.b|date of birth|born on)\b", re.I),
}


@cache
def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def pack_for(path: Path) -> Any:
    pack = load(path)["pack"]
    library = PackLibrary((FIXTURE_ROOT,)) if path == TWIN else default_library()
    return library.combine(pack["jurisdiction"], pack["case_type"], pack["specialty"])


def rows(path: Path, *, planted: bool | None = None) -> list[dict[str, Any]]:
    return [r for r in load(path)["entries"] if planted is None or r["planted"] is planted]


def plain_words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{5,}", text.lower()))


def test_every_topic_of_the_pack_has_a_bundle_and_no_file_is_left_over() -> None:
    assert MAIN_TOPICS <= set(TOPIC_KEYS)
    assert {p.stem for p in FOCUS.glob("*.json")} == set(TOPIC_KEYS)


@every_bundle
def test_the_bundle_follows_the_schema(path: Path) -> None:
    validator = jsonschema_rs.validator_for(json.loads(SCHEMA.read_text()))
    assert [list(e.instance_path) for e in validator.iter_errors(load(path))] == []
    assert load(path)["topic"] == path.stem


@pytest.mark.parametrize(
    "change",
    [
        {"must_raise": ["guesswork"]},
        {"hard_case": "easy"},
        {"mention": "perhaps"},
        {"relevant_words": []},
        {"event_date": "last spring"},
        {"surprise": 1},
    ],
    ids=lambda c: next(iter(c)),
)
def test_the_schema_refuses_a_malformed_planted_row(change: dict[str, Any]) -> None:
    validator = jsonschema_rs.validator_for(json.loads(SCHEMA.read_text()), validate_formats=True)
    good = load(TWIN)
    row = rows(TWIN, planted=True)[0]
    assert validator.is_valid({**good, "entries": [row]})
    assert not validator.is_valid({**good, "entries": [{**row, **change}]})


def test_row_ids_are_unique_across_all_bundles() -> None:
    counts = Counter(r["id"] for path in FILES for r in rows(path))
    assert [i for i, n in counts.items() if n > 1] == []


@every_bundle
def test_no_two_rows_of_a_bundle_have_the_same_text(path: Path) -> None:
    counts = Counter(r["text"] for r in rows(path))
    assert [r["id"] for r in rows(path) if counts[r["text"]] > 1] == []


@every_bundle
def test_every_hard_case_kind_is_planted_often_enough(path: Path) -> None:
    per_kind, irrelevant, lookalikes = (3, 140, 30) if path.stem in MAIN_TOPICS else (1, 20, 6)
    counts = Counter(r["hard_case"] for r in rows(path, planted=True))
    assert set(counts) == HARD_CASES
    assert {k: n for k, n in counts.items() if n < per_kind} == {}
    assert len(rows(path, planted=False)) >= irrelevant
    assert sum(r["lookalike"] for r in rows(path, planted=False)) >= lookalikes


@every_bundle
def test_the_relevant_words_are_in_the_text_exactly(path: Path) -> None:
    assert [r["id"] for r in rows(path, planted=True) if any(w not in r["text"] for w in r["relevant_words"])] == []


@every_bundle
def test_kinds_sources_and_the_core_agree_with_the_pack_and_the_period(path: Path) -> None:
    pack = pack_for(path)
    always = pack.focus_always_show()
    start, end = (dt.date.fromisoformat(load(path)["period"][k]) for k in ("start", "end"))
    assert start <= end
    kinds = {k["key"] for k in pack.entry_kinds()}
    sources = {s["key"] for s in pack.source_types()}
    assert [r["id"] for r in rows(path) if r["kind"] not in kinds or r["source_type"] not in sources] == []

    def core(row: dict[str, Any]) -> bool:
        return (
            row["event_date"] is None
            or start <= dt.date.fromisoformat(row["event_date"]) <= end
            or row["kind"] in always["entry_kinds"]
            or row["source_type"] in always["source_types"]
        )

    assert [r["id"] for r in rows(path) if r["core"] is not core(r)] == []


@every_bundle
def test_every_planted_row_has_a_route_unless_it_is_core_or_unreadable(path: Path) -> None:
    floor = pack_for(path).focus_unreadable()["min_ocr_confidence"]
    for row in rows(path, planted=True):
        unreadable = row.get("handwriting", False) or row.get("ocr_confidence", 1) < floor
        assert row["must_raise"] or row["core"] or unreadable, row["id"]
        # The AI read is only ever given readable entries outside the core.
        assert not ("ai_read" in row["must_raise"] and (row["core"] or unreadable)), row["id"]


@every_bundle
def test_each_hard_case_is_what_it_says(path: Path) -> None:
    bundle = load(path)
    start = bundle["period"]["start"]
    issue = plain_words(bundle["issue_text"]) | plain_words(path.stem.replace("_", " "))
    for row in rows(path, planted=True):
        case = row["hard_case"]
        if case == "relevant_negative":
            assert row["mention"] == "negated", row["id"]
        if case == "family_or_past_history":
            assert row["mention"] in {"family", "historical"}, row["id"]
        if case == "old_outside_period":
            assert not row["core"] and row["event_date"] < start, row["id"]
        if case == "code_only":
            assert row["must_raise"] == ["codes"], row["id"]
            assert all(re.fullmatch(r"ZZ[A-Z]\d{3}", w) for w in row["relevant_words"]), row["id"]
        if case == "different_wording":
            assert not plain_words(row["text"]) & issue, row["id"]
        if case == "poor_scan":
            assert row.get("handwriting") or "ocr_confidence" in row, row["id"]


@every_bundle
def test_nothing_in_a_bundle_looks_like_a_real_identifier(path: Path) -> None:
    texts = {r["id"]: r["text"] for r in rows(path)} | {"issue_text": load(path)["issue_text"]}
    found = [(i, name) for i, text in texts.items() for name, rx in IDENTIFIERS.items() if rx.search(text)]
    assert found == []
    people = [i for i, text in texts.items() if set(NAMED_PERSON.findall(text)) - PEOPLE]
    places = [i for i, text in texts.items() if set(NAMED_PLACE.findall(text)) - PLACES]
    assert (people, places) == ([], [])
