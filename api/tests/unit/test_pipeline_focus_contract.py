"""The per-issue contract of T-07d (P2c; seventh review B.1 to B.3, ninth review 6.5): the answer's shape, the server
checks of each entry, and what a cut-off or broken answer does. No database, no model; the answers are made by hand."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from jsonschema_rs import Draft202012Validator

from app.core.ai.kit import InvalidOutput, OutputTruncated
from app.core.errors import ProcessingPaused
from app.core.packs import default_library
from app.features.pipeline import focus_read
from app.features.pipeline.focus import Word
from app.features.pipeline.focus_read import Item
from tests.support.focus_answers import answer, cannot, entry, link, none
from tests.support.packs import FIXTURE

pytestmark = pytest.mark.anyio
PACK = default_library().combine(*FIXTURE.codes)
REASONS = tuple(r.key for r in PACK.focus_raise_reasons())
REASON = REASONS[0]


def item(words: int = 50, page: int = 1) -> Item:
    return Item(uuid.uuid4(), uuid.uuid4(), tuple(Word(f"p{page}w{n}", f"zz{n}") for n in range(1, words + 1)))


def valid(schema: Mapping[str, Any], value: Any) -> bool:
    return bool(Draft202012Validator(dict(schema)).is_valid(value))


def issues_of(n: int) -> list[dict[str, Any]]:
    return [none(i) for i in range(1, n + 1)]


def full(n: int, *results: dict[str, Any]) -> dict[str, Any]:
    return answer(entry("e1", *results, *issues_of(n)[len(results) :]))


@pytest.mark.parametrize("n", [1, 3, 10])
def test_the_schema_asks_for_exactly_one_result_for_each_issue(n: int) -> None:
    schema = focus_read.output_schema(PACK, entries=1, issues=n)
    assert valid(schema, full(n)), "positive control"
    assert not valid(schema, answer(entry("e1", *issues_of(n - 1))))
    assert not valid(schema, answer(entry("e1", *issues_of(n), none(1))))
    assert not valid(schema, answer(entry("e1", *issues_of(n - 1), none(n + 1)))), "an unknown issue"
    assert not valid(schema, answer(entry("e2", *issues_of(n)))), "an unknown entry"
    assert not valid(schema, answer()), "the entry is not answered"


@pytest.mark.parametrize("n", [1, 3, 10])
def test_the_schema_ties_the_reason_and_spans_to_the_grade(n: int) -> None:
    schema = focus_read.output_schema(PACK, entries=1, issues=n)
    span = ("p1w1", "p1w2")
    for grade in ("may", "clear"):
        assert valid(schema, full(n, link(1, grade, REASON, span)))
        assert valid(schema, full(n, link(1, grade, REASON, span, span)))
        assert not valid(schema, full(n, {"issue": "i1", "grade": grade}))
        assert not valid(schema, full(n, link(1, grade, REASON)))
        assert not valid(schema, full(n, link(1, grade, REASON, span, span, span)))
        assert not valid(schema, full(n, link(1, grade, "zz_no_such", span)))
    for grade in ("none", "cannot_assess"):
        assert valid(schema, full(n, {"issue": "i1", "grade": grade}))
        assert not valid(schema, full(n, link(1, grade, REASON, span)))
        assert not valid(schema, full(n, {"issue": "i1", "grade": grade, "reason": REASON}))
    assert not valid(schema, full(n, {"issue": "i1", "grade": "certain"}))


def test_the_schema_has_no_field_for_a_sentence() -> None:
    schema = focus_read.output_schema(PACK, entries=2, issues=2)
    assert not valid(schema, {**full(2), "summary": "zz"})
    assert not valid(schema, answer(entry("e1", {**none(1), "note": "zz"}, none(2)), entry("e2", *issues_of(2))))


@pytest.mark.parametrize("word_id", ["p1w1", "p99999w99999"])
def test_a_word_id_of_the_records_is_accepted(word_id: str) -> None:
    schema = focus_read.output_schema(PACK, entries=1, issues=1)
    assert valid(schema, full(1, link(1, "clear", REASON, (word_id, word_id))))


@pytest.mark.parametrize("word_id", ["p0w1", "p1w0", "P1W1", "p100000w1", "p1w100000", "w1"])
def test_any_other_word_id_is_refused(word_id: str) -> None:
    schema = focus_read.output_schema(PACK, entries=1, issues=1)
    assert not valid(schema, full(1, link(1, "clear", REASON, (word_id, word_id))))


def test_the_kit_refuses_only_an_answer_broken_as_a_whole() -> None:
    task = focus_read.task_for(PACK, entries=2, issues=2)
    assert task.accepts is not None
    bad_entry = answer(entry("e1", none(1)), entry("e2", none(1), none(9)))
    assert valid(task.accepts, bad_entry), "a wrong entry is the server's to refuse, and the others are kept"
    for broken in ({}, answer(entry("e1", *issues_of(2))), answer(entry("e9", *issues_of(2)), entry("e2")), {"x": 1}):
        assert not valid(task.accepts, broken)


def checked(items: Sequence[Item], found: Mapping[str, Any], issues: int = 2) -> dict[uuid.UUID, focus_read.Read]:
    return focus_read.checked(items, found, REASONS, issues)


def test_a_positive_keeps_its_words_and_what_was_assessed() -> None:
    first, second = item(), item()
    got = checked(
        [first, second],
        answer(
            entry("e1", none(1), link(2, "clear", REASON, ("p1w2", "p1w4"), ("p1w9", "p1w9"))),
            entry("e2", cannot(1), none(2)),
        ),
    )
    read = got[first.entry_id]
    assert (read.grade, read.reason_key) == ("clear", REASON)
    assert read.word_ids == ("p1w2", "p1w3", "p1w4", "p1w9")
    assert read.assessed == tuple(w.word_id for w in first.words)
    assert [(i.grade, i.reason_key, i.word_ids) for i in read.issues] == [
        ("none", None, ()),
        ("clear", REASON, read.word_ids),
    ]
    assert got[second.entry_id].grade == "cannot_assess", "never taken for no link"


BAD_ENTRIES = {
    "an issue missing": [none(1)],
    "an issue repeated": [none(1), none(1)],
    "an issue unknown": [none(1), none(3)],
    "too many": [none(1), none(2), none(2)],
    "a positive without a reason": [
        none(1),
        {"issue": "i2", "grade": "clear", "spans": [{"from": "p1w1", "to": "p1w1"}]},
    ],
    "a positive without a span": [none(1), {"issue": "i2", "grade": "may", "reason": REASON, "spans": []}],
    "a reason the pack lacks": [none(1), link(2, "may", "zz_no_such", ("p1w1", "p1w1"))],
    "a none with spans": [none(1), link(2, "none", REASON, ("p1w1", "p1w1"))],
    "an unknown grade": [none(1), {"issue": "i2", "grade": "certain"}],
    "a reversed span": [none(1), link(2, "clear", REASON, ("p1w4", "p1w2"))],
    "a span into another entry": [none(1), link(2, "clear", REASON, ("p1w1", "p2w1"))],
    "an unknown word": [none(1), link(2, "clear", REASON, ("p1w1", "p1w999"))],
    "forty one words": [none(1), link(2, "clear", REASON, ("p1w1", "p1w41"))],
    "forty one words in two spans": [none(1), link(2, "clear", REASON, ("p1w1", "p1w40"), ("p1w41", "p1w41"))],
    "not a list": "zz",
}


@pytest.mark.parametrize("name", sorted(BAD_ENTRIES))
def test_each_check_fails_only_its_own_entry(name: str) -> None:
    first, second = item(), item(page=2)
    found = answer({"entry": "e1", "issue_results": BAD_ENTRIES[name]}, entry("e2", *issues_of(2)))
    assert list(checked([first, second], found)) == [second.entry_id]


def test_forty_words_are_kept() -> None:
    only = item()
    got = checked([only], answer(entry("e1", none(1), link(2, "clear", REASON, ("p1w1", "p1w40")))))
    assert len(got[only.entry_id].word_ids) == 40


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"results": "zz"},
        answer(entry("e1", *issues_of(2))),
        answer(entry("e1", *issues_of(2)), entry("e1", *issues_of(2))),
        answer(entry("e1", *issues_of(2)), entry("e3", *issues_of(2))),
    ],
)
def test_a_broken_answer_is_a_structural_failure(broken: Mapping[str, Any]) -> None:
    assert focus_read.structural([item(), item()], broken)


class Asked:
    """Answers each ask with a step of a script: an answer, an error, or a function of the entries asked about."""

    def __init__(self, *script: Any) -> None:
        self.script, self.items = list(script), list[list[uuid.UUID]]()

    async def __call__(self, items: Sequence[Item]) -> Mapping[str, Any]:
        self.items.append([i.entry_id for i in items])
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        found: Mapping[str, Any] = step(items) if callable(step) else step
        return found


def all_none(items: Sequence[Item], n: int = 1) -> dict[str, Any]:
    return answer(*(entry(f"e{at}", *issues_of(n)) for at in range(1, len(items) + 1)))


async def test_a_wrong_entry_is_asked_about_alone_once_and_the_others_are_kept() -> None:
    items = [item(), item()]
    half = answer(entry("e1", *issues_of(1)), entry("e2", none(9)))
    ask = Asked(half, all_none)
    done = await focus_read.read_batch(ask, items, REASONS, 1)
    assert set(done.reads) == {i.entry_id for i in items} and done.failed == set()
    assert ask.items == [[i.entry_id for i in items], [items[1].entry_id]]


async def test_a_second_wrong_answer_fails_that_entry_only() -> None:
    items = [item(), item()]
    half = answer(entry("e1", *issues_of(1)), entry("e2", none(9)))
    done = await focus_read.read_batch(Asked(half, answer(entry("e1", none(9)))), items, REASONS, 1)
    assert set(done.reads) == {items[0].entry_id} and done.failed == {items[1].entry_id}


@pytest.mark.parametrize("failure", [InvalidOutput(), {"results": []}])
async def test_a_structural_failure_is_retried_once_and_then_fails_the_batch(failure: Any) -> None:
    items = [item(), item()]
    ask = Asked(failure, failure)
    done = await focus_read.read_batch(ask, items, REASONS, 1)
    assert done.reads == {} and done.failed == {i.entry_id for i in items}
    # the kit has already asked twice when it raises InvalidOutput
    assert len(ask.items) == (1 if isinstance(failure, InvalidOutput) else 2)


async def test_a_cut_off_batch_is_split_and_each_half_sent_once() -> None:
    items = [item() for _ in range(4)]
    ask = Asked(OutputTruncated(), all_none, all_none)
    done = await focus_read.read_batch(ask, items, REASONS, 1)
    ids = [i.entry_id for i in items]
    assert ask.items == [ids, ids[:2], ids[2:]]
    assert set(done.reads) == set(ids) and done.failed == set()


async def test_a_batch_of_one_that_is_cut_off_fails() -> None:
    ask = Asked(OutputTruncated(), OutputTruncated(), OutputTruncated())
    items = [item(), item()]
    done = await focus_read.read_batch(ask, items, REASONS, 1)
    assert done.reads == {} and done.failed == {i.entry_id for i in items}
    assert [len(asked) for asked in ask.items] == [2, 1, 1]


async def test_a_busy_model_fails_no_entry() -> None:
    done = await focus_read.read_batch(Asked(ProcessingPaused("service_busy")), [item()], REASONS, 1)
    assert done.reads == {} and done.failed == set() and done.paused == "service_busy"


def test_issue_groups_are_joined_only_when_every_group_answered() -> None:
    only = item()
    first = checked([only], answer(entry("e1", none(1), none(2))))[only.entry_id]
    second = checked([only], answer(entry("e1", link(1, "may", REASON, ("p1w1", "p1w2")))), 1)[only.entry_id]
    joined = focus_read.joined([first, second])
    assert (joined.grade, len(joined.issues), joined.word_ids) == ("may", 3, ("p1w1", "p1w2"))


def test_ten_issues_at_most_go_in_one_request() -> None:
    groups = focus_read.issue_groups([f"zz{n}" for n in range(11)])
    assert [len(g) for g in groups] == [10, 1]
    text = focus_read.request_text(groups[0][:2], [item(2)], lambda raw: raw)
    assert "- i1: zz0\n- i2: zz1" in text


def test_the_prompt_asks_for_grades_keys_and_word_ids() -> None:
    prompt = (Path(focus_read.__file__).parent / "prompts" / "t07d.txt").read_text().lower()
    for asked in ("issue_results", "cannot_assess", "spans", "from", "to", "reason"):
        assert asked in prompt
