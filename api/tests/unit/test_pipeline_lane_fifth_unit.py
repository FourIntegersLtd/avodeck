"""Fifth-round review findings on the lane wiring (P1f): the parts that need no database."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.features.pipeline import lane_extract, merge, repo, service
from app.features.pipeline.lane_types import PointedFact
from tests.unit.test_pipeline_lane_fourth_unit import MORE, RULES, TEXTS, held, new

FEWER = {"test": "Potassium"}
GONE = {"test": ["x1"]}


def claim(old: list[repo.HeldFact], fact: PointedFact) -> tuple[bool, set[int]]:
    matched: set[int] = set()
    run: Any = SimpleNamespace(rules=RULES, date_of=merge.as_text)
    return bool(lane_extract._Run.already_held(run, fact, old, TEXTS, matched)), matched


def test_a_refused_fact_matches_only_exactly() -> None:
    assert not claim([held("rejected", FEWER, GONE, ["x1"])], new(MORE))[0]
    assert claim([held("rejected", FEWER, GONE, ["x1"])], new({"test": ("Potassium", "w1")}))[0]


def test_an_exact_match_is_taken_before_a_subset() -> None:
    exact = held("verified", {n: v for n, (v, _) in MORE.items()}, {"test": ["x1"]}, ["x1"])
    assert claim([held("verified", FEWER, GONE, ["x1"]), exact], new(MORE)) == (True, {1})


def texts(*words: str, prefix: str = "w") -> list[tuple[str, str]]:
    return [(f"{prefix}{n}", w) for n, w in enumerate(words, start=1)]


@pytest.mark.parametrize("words,value", [(("45", "%"), "45%"), (("<", "60"), "<60")], ids=["percent", "less than"])
def test_a_value_with_its_sign_in_a_word_of_its_own_is_found_again(words: tuple[str, str], value: str) -> None:
    assert service._same_words(list(words), value, texts("was", *words, prefix="n")) == ["n2", "n3"]


@pytest.mark.parametrize("words", [("<", "60"), ("45", "%"), (":", "60")], ids=["sign", "percent", "colon"])
def test_a_word_without_atoms_stays_with_its_field(words: tuple[str, str]) -> None:
    old, now = dict(texts(*words)), dict(texts(*words, prefix="n"))
    assert service._moved_fields({"value": ["w1", "w2"]}, ["w1", "w2"], old, ["n1", "n2"], now) == {
        "value": ["n1", "n2"]
    }


def test_a_sign_read_apart_this_time_joins_its_number() -> None:
    moved = service._moved_fields({"value": ["w1"]}, ["w1"], {"w1": "<60"}, ["n1", "n2"], {"n1": "<", "n2": "60"})
    assert moved == {"value": ["n1", "n2"]}


APART = texts("Potassium", "level", "5.9", "mmol")
AGAIN = texts("old", "Potassium", "level", "5.9", "mmol", prefix="n")


def moved(value: str, new_words: list[tuple[str, str]]) -> list[str] | None:
    return service._moved_words(["w1", "w3", "w4"], value, APART, new_words)


def test_each_run_of_a_fact_whose_words_stand_apart_is_found_again() -> None:
    assert moved("Potassium 5.9 mmol", AGAIN) == ["n2", "n4", "n5"]


@pytest.mark.parametrize(
    "now",
    [
        texts("Potassium", "level", "6.4", "mmol", prefix="n"),  # a run is missing
        texts("5.9", "mmol", "level", "Potassium", prefix="n"),  # the order changed
        texts("Potassium", "Potassium", "level", "5.9", "mmol", prefix="n"),  # which one is meant is not clear
    ],
    ids=["missing", "order", "ambiguous"],
)
def test_a_fact_whose_runs_cannot_be_placed_is_not_moved(now: list[tuple[str, str]]) -> None:
    assert moved("Potassium 5.9 mmol", now) is None


def test_a_value_the_runs_do_not_show_is_not_moved() -> None:
    assert moved("Potassium 5.8 mmol", AGAIN) is None
