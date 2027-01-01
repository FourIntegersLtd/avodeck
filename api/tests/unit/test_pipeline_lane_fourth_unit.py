"""Fourth round of review findings on the lane wiring: which new fact is one the case already holds."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.features.pipeline import lane_extract, merge, repo
from app.features.pipeline.lane_types import FieldValue, PointedFact

RULES = SimpleNamespace(identity_fields={"result": ("test", "value")}, mandatory_fields={})
TEXTS = {"w1": "Potassium", "w2": "5.9", "w3": "3.5-5.3", "w4": "today", "w5": "6.4"}


def held(status: str, fields: dict[str, Any], field_word_ids: dict[str, list[str]], ids: list[str]) -> repo.HeldFact:
    return repo.HeldFact("result", status, "old", "old", fields, field_word_ids, ids)


def new(fields: dict[str, tuple[str, str]]) -> PointedFact:
    return PointedFact(
        kind="result",
        entry_anchor="w1",
        occurrence_id="w1",
        fields={name: FieldValue(value, (word,)) for name, (value, word) in fields.items()},
        value="",
        word_ids=tuple(word for _, word in fields.values()),
    )


def same(old: repo.HeldFact, fact: PointedFact) -> bool:
    return bool(
        lane_extract._Run.already_held(SimpleNamespace(rules=RULES, date_of=merge.as_text), fact, [old], TEXTS, set())
    )  # type: ignore[arg-type]


MORE = {"test": ("Potassium", "w1"), "value": ("5.9", "w2"), "reference_range": ("3.5-5.3", "w3")}


def test_the_same_value_words_with_a_field_added_are_one_fact() -> None:
    # Changed by the expert, and holding a word beside its fields: neither the values nor the word sets match.
    old = held("edited", {"test": "Potassium", "value": "5.8"}, {"test": ["w1"], "value": ["w2"]}, ["w1", "w2", "w4"])
    assert same(old, new(MORE))


@pytest.mark.parametrize("status", ["verified", "rejected"])
def test_a_fact_whose_words_are_gone_matches_an_answer_that_only_adds_fields(status: str) -> None:
    old = held(status, {"test": "Potassium", "value": "5.9"}, {"test": ["x1"], "value": ["x2"]}, ["x1", "x2"])
    assert same(old, new(MORE)) is (status == "verified")  # a refusal stands only for exactly what was refused


def test_another_result_is_another_fact() -> None:
    old = held("verified", {"test": "Potassium", "value": "5.9"}, {"test": ["x1"], "value": ["x2"]}, ["x1", "x2"])
    assert not same(old, new({"test": ("Potassium", "w1"), "value": ("6.4", "w5")}))
