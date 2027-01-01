"""The offline harness for the focused review searches (decision 0048, point 10; `make eval-focus`).

It runs each search that exists through the real scoring code over the planted bundles and lists, as counts and row
ids, what each raised and missed. These tests check the harness and its gate over the fixture twin (made-up words).
The launch bundles are only checked to run: what they miss is a finding for `BASELINE.md`, never a test to tune to.
"""

from __future__ import annotations

import json
import re
import socket
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.core.packs import PackLibrary
from app.evals import focus_routes, focus_vectors
from app.evals.focus_routes import Bundle, NotRun
from app.features.pipeline import focus, focus_read
from tests.support.packs import FIXTURE_ROOT, REPO

TWIN = REPO / "api" / "tests" / "fixtures" / "focus" / "zz_alpha_topic.json"
WORDS_ROWS = {"zza-p04", "zza-p06", "zza-p08", "zza-p12"}


@pytest.fixture(scope="module")
def twin() -> Bundle:
    return focus_routes.load(TWIN, PackLibrary((FIXTURE_ROOT,)))


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[Any, Any]]:
    """The registry, put back afterwards."""
    monkeypatch.setattr(focus_routes, "REGISTRY", dict(focus_routes.REGISTRY))
    yield focus_routes.REGISTRY


def close_to(*close: str) -> Any:
    """A stand-in meaning search: these rows are close to the issue, every other row is not."""
    return lambda bundle: {row["id"]: {"similarity": 0.9 if row["id"] in close else 0.0} for row in bundle.rows}


# The words search over the fixture twin ------------------------------------------------------------------


def test_the_words_search_passes_its_gate_over_the_twin(twin: Bundle) -> None:
    assert twin.assigned("words") == WORDS_ROWS
    assert focus_routes.gate(twin, "words") == []


def test_the_report_lists_raises_and_misses_by_search_and_hard_case(twin: Bundle) -> None:
    report = focus_routes.report(twin)
    words = report.routes["words"]
    assert words.state == "ran"
    assert {case: (found.raised, found.missed) for case, found in words.by_case.items()} == {
        "relevant_negative": (("zza-p04",), ()),
        "abbreviation": (("zza-p06",), ()),
        "old_outside_period": (("zza-p08",), ()),
        "family_or_past_history": (("zza-p12",), ()),
    }
    assert words.irrelevant == ("zza-n002",)
    # Neither core nor unreadable, and no search that ran raised them.
    assert report.missed_by_all == (
        "zza-p05",
        "zza-p07",
        "zza-p09",
        "zza-p10",
        "zza-p11",
    )


def test_searches_that_do_not_exist_yet_are_not_run_and_never_a_miss(twin: Bundle) -> None:
    report = focus_routes.report(twin)
    assert list(report.routes) == ["words", "codes", "meaning", "rules", "ai_read"]
    for key in ("codes", "ai_read"):
        assert report.routes[key].state == "not run"
        assert report.routes[key].by_case and all(not f.raised for f in report.routes[key].by_case.values())
    text = focus_routes.as_text([report])
    assert re.search(r"^ *codes: not run", text, re.M)


def test_core_and_unreadable_rows_are_never_missed_by_all(twin: Bundle) -> None:
    rows = [
        {**row, **change}
        for row in twin.rows
        for change in [
            {"event_date": None} if row["id"] == "zza-p05" else {"handwriting": True} if row["id"] == "zza-p07" else {}
        ]
    ]
    missed = focus_routes.report(replace(twin, rows=tuple(rows))).missed_by_all
    assert "zza-p10" in missed and not {"zza-p05", "zza-p07"} & set(missed)


# Plugging a new search in --------------------------------------------------------------------------------


def test_a_new_search_plugs_in_by_registering_one_function(twin: Bundle, registered: dict[Any, Any]) -> None:
    del registered["meaning"]
    focus_routes.route("meaning")(close_to("zza-p09", "zza-n004"))
    report = focus_routes.report(twin)
    meaning = report.routes["meaning"]
    assert meaning.state == "ran"
    assert meaning.by_case["mixed_page"].raised == ("zza-p09",)
    assert meaning.by_case["different_wording"].missed == ("zza-p11",)
    assert meaning.irrelevant == ("zza-n004",)
    assert "zza-p09" not in report.missed_by_all and "zza-p11" in report.missed_by_all
    assert focus_routes.gate(twin, "meaning") == ["meaning did not raise zza-p11"]
    assert focus_routes.gate(twin, "words") == []


def test_a_search_is_registered_once_and_only_under_a_known_key(registered: dict[Any, Any]) -> None:
    with pytest.raises(ValueError, match="words"):
        focus_routes.route("words")(close_to())
    with pytest.raises(ValueError, match="guesswork"):
        focus_routes.route("guesswork")(close_to())  # type: ignore[arg-type]


def test_a_row_a_search_gave_no_answer_for_is_listed_as_not_covered(twin: Bundle, registered: dict[Any, Any]) -> None:
    registered["meaning"] = lambda bundle: {"zza-p09": {"similarity": 0.9}}
    meaning = focus_routes.report(twin).routes["meaning"]
    assert meaning.state == "ran" and len(meaning.not_covered) == len(twin.rows) - 1


def test_a_search_that_fails_is_stated_and_fails_its_gate(twin: Bundle, registered: dict[Any, Any]) -> None:
    def broken(bundle: Bundle) -> Any:
        raise RuntimeError("alphaterm on the page")

    registered["meaning"] = broken
    report = focus_routes.report(twin)
    assert report.routes["meaning"].state == "failed"
    assert report.routes["words"].by_case["relevant_negative"].raised == ("zza-p04",)
    text = focus_routes.as_text([report])
    assert "meaning: failed (RuntimeError)" in text and "alphaterm" not in text
    assert focus_routes.gate(twin, "meaning") == ["meaning: failed (RuntimeError)"]


def test_a_gate_for_a_search_that_did_not_run_does_not_pass(twin: Bundle) -> None:
    (problem,) = focus_routes.gate(twin, "codes")
    assert problem.startswith("codes: not run")


def test_the_gate_catches_a_search_whose_absence_lowers_another(
    twin: Bundle, registered: dict[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate is not a tautology: with scoring that drops the meaning raise when the words search is off, it fails."""
    registered["meaning"] = close_to("zza-p09")
    assert focus_routes.gate(twin, "words") == []
    real = focus.score_entry

    def leaky(entry: Any, terms: Any, rules: Any, **given: Any) -> Any:
        if not given.get("by_words"):
            given.pop("similarity", None)
        return real(entry, terms, rules, **given)

    monkeypatch.setattr(focus, "score_entry", leaky)
    assert focus_routes.gate(twin, "words") == [
        "with words off, meaning no longer raises zza-p09",
        "with words failing, meaning no longer raises zza-p09",
    ]


# What it prints ------------------------------------------------------------------------------------------


def test_the_launch_bundles_run_offline_and_print_only_counts_and_ids(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: Any, **__: Any) -> Any:
        raise AssertionError("the harness must not open a connection")

    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)
    assert focus_routes.main([]) == 0
    out = capsys.readouterr().out
    assert "%" not in out and "recall" not in out.lower() and not re.search(r"\d\.\d", out)
    files = focus_routes.bundle_files()
    assert files and all(path.stem in out for path in files)
    texts = [r["text"] for path in files for r in json.loads(path.read_text())["entries"]]
    assert not [n for n, text in enumerate(texts) if len(text) > 12 and text in out]


def test_the_written_baseline_makes_no_claim_about_real_records() -> None:
    written = "\n".join(p.read_text() for p in (REPO / "evals").glob("*/*/*/focus/BASELINE.md"))
    assert written and "%" not in written and "recall" not in written.lower()


# Stored vectors ------------------------------------------------------------------------------------------


def test_the_stored_vectors_are_for_the_rows_of_the_bundles_as_they_stand() -> None:
    """A row added or reworded needs `make eval-focus-vectors` (the free local model). Ids only on failure."""
    for folder in {path.parent for path in focus_routes.bundle_files()}:
        stored = focus_vectors.read(folder)
        assert stored is not None and stored.model == "bge-small-en-v1.5-onnx-int8"
        rows = {r["id"]: r["text"] for p in sorted(folder.glob("*.json")) for r in json.loads(p.read_text())["entries"]}
        assert set(stored.row_ids) == set(rows)
        assert [i for i, text in rows.items() if stored.passage(text) is None] == []


def test_the_meaning_search_does_not_run_without_stored_vectors(twin: Bundle, tmp_path: Path) -> None:
    assert focus_vectors.read(tmp_path) is None
    with pytest.raises(NotRun, match="no stored vectors"):
        focus_routes.REGISTRY["meaning"](twin)


def test_vectors_survive_storage_and_a_changed_text_has_none(tmp_path: Path) -> None:
    unit = tuple([0.6, 0.8] + [0.0] * 382)
    focus_vectors.write(tmp_path, "zz-model", {"zza-p01": "zz one"}, {"zz one": unit}, {"zz ask": unit})
    stored = focus_vectors.read(tmp_path)
    assert stored is not None and stored.model == "zz-model"
    kept, asked = stored.passage("zz one"), stored.question("zz ask")
    assert kept is not None and asked is not None
    assert focus.cosine(kept, unit) > 0.999 and focus.cosine(asked, unit) > 0.999
    assert stored.passage("zz two") is None and stored.passage("zz ask") is None


# Recorded answers of the AI read ---------------------------------------------------------------------------


def recorded_answers(folder: Path, prompt_version: str, *word_ids: str) -> None:
    """Made by hand for this test: the answer about two rows of the twin."""
    (folder / "ai_read").mkdir()
    spans = [{"from": word_ids[0], "to": word_ids[-1]}]
    link = {"issue": "i1", "grade": "clear", "reason": "zz_visit", "spans": spans}
    results = [
        {"entry": "e1", "issue_results": [link]},
        {"entry": "e2", "issue_results": [{"issue": "i1", "grade": "none"}]},
    ]
    batches = [{"rows": ["zza-p07", "zza-p09"], "answer": {"results": results}}]
    (folder / "ai_read" / "zz_alpha_topic.json").write_text(
        json.dumps({"model_id": "zz", "prompt_version": prompt_version, "batches": batches})
    )


def test_the_ai_read_runs_only_from_recorded_answers(twin: Bundle, tmp_path: Path) -> None:
    waiting = focus_routes.report(twin).routes["ai_read"]
    assert (waiting.state, waiting.reason) == ("not run", "no recorded answers")
    recorded_answers(tmp_path, focus_read.PROMPT_VERSION, "w1")
    sort = focus_routes.sort(replace(twin, folder=tmp_path))
    assert sort.raised("ai_read") == {"zza-p07"}
    assert set(sort.outcomes["ai_read"].inputs or {}) == {"zza-p07", "zza-p09"}, "the other rows are not covered"


def test_a_recorded_answer_goes_through_the_products_own_checks(twin: Bundle, tmp_path: Path) -> None:
    recorded_answers(tmp_path, focus_read.PROMPT_VERSION, "w999")
    sort = focus_routes.sort(replace(twin, folder=tmp_path))
    assert set(sort.outcomes["ai_read"].inputs or {}) == {"zza-p09"}


def test_answers_recorded_with_another_prompt_are_not_used(twin: Bundle, tmp_path: Path) -> None:
    recorded_answers(tmp_path, "an older prompt", "w1")
    outcome = focus_routes.sort(replace(twin, folder=tmp_path)).outcomes["ai_read"]
    assert (outcome.state, outcome.reason) == ("not run", "the recorded answers are for another prompt")
