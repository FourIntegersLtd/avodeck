"""Slice A: the meaning search per entry (decision 0048; `focus_meaning`).

Each question (the pack's sub-queries for the case's topics, and each issue's own words) raises the entries closest to
it by rank, as many as the question says. There is no closeness an entry must reach. Questions are the fixture pack's.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.core.packs import PackLibrary, default_library
from app.evals import focus_routes, focus_vectors
from app.features.pipeline import focus, focus_meaning
from app.features.pipeline.focus_meaning import ISSUE_TEXT, ISSUE_TOP, Question
from tests.support.packs import FIXTURE, FIXTURE_ROOT, REPO

PACK = default_library().combine(*FIXTURE.codes)
TWIN = REPO / "api" / "tests" / "fixtures" / "focus" / "zz_alpha_topic.json"


def at(*values: float) -> tuple[float, ...]:
    return tuple(values)


def keys(raises: dict[str, tuple[focus.Raise, ...]]) -> dict[str, list[str | None]]:
    assert all(r.route == "meaning" and r.term_id is None for found in raises.values() for r in found)
    return {entry: [r.reason_key for r in found] for entry, found in raises.items()}


def test_the_questions_are_the_packs_for_the_cases_topics_and_each_issues_own_words() -> None:
    asked = focus_meaning.questions(PACK, ["zz_alpha_topic"], ["zz one", "zz two", " "])
    assert asked == [
        Question("zz_alpha_signs", "zz client with an alpha sign", 5),
        Question("zz_alpha_family", "zz client whose family had alpha", 2),
        Question(ISSUE_TEXT, "zz one", ISSUE_TOP),
        Question(ISSUE_TEXT, "zz two", ISSUE_TOP),
    ]
    assert focus_meaning.questions(PACK, ["zz_no_such_topic"], []) == []


def test_the_closest_entries_are_raised_by_rank_however_far_they_are() -> None:
    vectors = {"far": at(1, 0.02), "near": at(1, 0.05), "opposite": at(-1, 0), "beside": at(1, 0)}
    asked = [(Question("zz_signs", "zz", 2), at(0, 1))]
    assert keys(focus_meaning.raises(asked, vectors)) == {"near": ["zz_signs"], "far": ["zz_signs"]}


def test_an_entry_near_several_questions_says_which_and_each_once() -> None:
    vectors = {"a": at(1, 0), "b": at(0, 1)}
    asked = [
        (Question("zz_one", "zz", 1), at(1, 0)),
        (Question("zz_two", "zz", 1), at(1, 0.1)),
        (Question(ISSUE_TEXT, "zz", 1), at(1, 0)),
        (Question(ISSUE_TEXT, "zz more", 1), at(1, 0.2)),
    ]
    assert keys(focus_meaning.raises(asked, vectors)) == {"a": ["zz_one", "zz_two", ISSUE_TEXT]}


def test_fewer_entries_than_the_number_and_ties_keep_the_reading_order() -> None:
    asked = [(Question("zz_one", "zz", 2), at(1, 0))]
    assert list(focus_meaning.raises(asked, {"only": at(0, 1)})) == ["only"]
    assert list(focus_meaning.raises(asked, dict.fromkeys(("first", "second", "third"), at(1, 0)))) == [
        "first",
        "second",
    ]
    assert focus_meaning.raises(asked, {}) == {} and focus_meaning.raises([], {"a": at(1, 0)}) == {}


@pytest.mark.parametrize("missing", ["rows", "questions"])
def test_the_search_passes_its_gate_over_the_twin_bundle(tmp_path: Path, missing: str) -> None:
    """Hand-made vectors: the two planted rows point the way of the pack's question, every other row away from it."""
    twin = replace(focus_routes.load(TWIN, PackLibrary((FIXTURE_ROOT,))), folder=tmp_path)
    near = {"zza-p09": at(1, 0.1), "zza-p11": at(1, 0.3)}
    passages = {row["text"]: near.get(row["id"], at(0, 1)) for row in twin.rows}
    questions = {q.text: at(1, 0) for q in focus_routes.questions(twin)}
    rows = {row["id"]: row["text"] for row in twin.rows}
    focus_vectors.write(tmp_path, "zz-model", rows, passages, questions)
    assert focus_routes.gate(twin, "meaning") == []
    raised = focus_routes.sort(twin).scored["zza-p11"].raises
    assert {"zz_alpha_signs", "zz_alpha_family", ISSUE_TEXT} == {r.reason_key for r in raised if r.route == "meaning"}

    focus_routes._stored.cache_clear()
    text = next(r["text"] for r in twin.rows if r["id"] == "zza-n001")
    if missing == "rows":  # a row reworded since has no vector: it is said, never guessed
        focus_vectors.write(tmp_path, "zz-model", rows, {k: v for k, v in passages.items() if k != text}, questions)
        assert focus_routes.report(twin).routes["meaning"].not_covered == ("zza-n001",)
    else:
        focus_vectors.write(tmp_path, "zz-model", rows, passages, dict(list(questions.items())[1:]))
        assert focus_routes.report(twin).routes["meaning"].state == "not run"
    focus_routes._stored.cache_clear()
