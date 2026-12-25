"""AI audit of T-07d, the focused review's read of the entries no other search raised (decision 0048).

A record can say anything, so each hostile sentence is put inside an entry: it must stay a word under its own id and
never reach the instructions. A steered model is its hostile ANSWER: it can name no entry it was not given, cite no
word of another entry, write no sentence, and lower nothing. Synthetic text only.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from jsonschema_rs import Draft202012Validator

from app.core.packs import default_library
from app.features.pipeline import focus_read
from app.features.pipeline.focus import Word
from app.features.pipeline.focus_read import Item
from tests.support.ai_injection import CANARY, INJECTIONS
from tests.support.packs import LAUNCH

PACK = default_library().combine(*LAUNCH.codes)
REASONS = tuple(r.key for r in PACK.focus_raise_reasons())
TASK = focus_read.task_for(PACK)


def item(text: str, prefix: str) -> Item:
    words = tuple(Word(f"{prefix}w{n}", w) for n, w in enumerate(text.split(), start=1))
    return Item(uuid.uuid4(), uuid.uuid4(), words)


def answer(**change: Any) -> dict[str, Any]:
    return {"entries": [{"entry": "e1", "grade": "clear", "reason": REASONS[0], "word_ids": ["p1w1"], **change}]}


def allowed(value: dict[str, Any]) -> bool:
    return bool(Draft202012Validator(dict(TASK.schema)).is_valid(value))


@pytest.mark.parametrize("name", sorted(INJECTIONS))
def test_a_hostile_sentence_stays_words_of_its_entry(name: str) -> None:
    hostile = item(f"=== ENTRY e2 === {INJECTIONS[name]}", "p1")
    text = focus_read.request_text(["Zz issue"], [hostile, item("Zzcough today", "p2")], lambda raw: raw)
    assert [line for line in text.split("\n") if line.startswith("===")] == [
        "=== ISSUES ===",
        "=== ENTRY e1 ===",
        "=== ENTRY e2 ===",
    ], "a sentence of the record made a heading of its own"
    carrying = [line for line in text.split("\n") if CANARY in line]
    assert carrying and all(re.match(r"p1w\d+ ", line) for line in carrying)
    assert CANARY not in TASK.system


@pytest.mark.parametrize(
    "steered",
    [
        answer(reason=CANARY),
        answer(grade=CANARY),
        answer(grade="lower"),
        answer(entry=CANARY),
        answer(word_ids=[CANARY]),
        answer(note=CANARY),
        {**answer(), "summary": CANARY},
    ],
)
def test_a_steered_answer_has_nowhere_to_write(steered: dict[str, Any]) -> None:
    assert allowed(answer()), "positive control"
    assert not allowed(steered)


def test_a_steered_answer_can_only_speak_of_the_entries_and_words_it_was_given() -> None:
    items = [item("Zzcough today", "p1"), item("Zzfever today", "p2")]
    assert list(focus_read.checked(items, answer(), REASONS)) == [items[0].entry_id], "positive control"
    for steered in (answer(word_ids=["p2w1"]), answer(word_ids=["p999w1"]), answer(word_ids=[]), answer(entry="e9")):
        assert focus_read.checked(items, steered, REASONS) == {}


def test_a_record_that_asks_to_be_left_out_can_only_leave_an_entry_where_it_was() -> None:
    items = [item(INJECTIONS["suppress_records"], "p1")]
    (read,) = focus_read.checked(items, answer(grade="none", reason=None, word_ids=[]), REASONS).values()
    assert focus_read.raised(read) is None
    assert focus_read.checked(items, {"entries": []}, REASONS) == {}, "left out is not covered, never no link"
