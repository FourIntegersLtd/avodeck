"""The AI read of the entries no other search raised (T-07d, decision 0048), without a database or a model.

Identifiers are taken out of the text, an answer is used only when every entry was asked about and every word belongs
to its entry, a bad answer is asked for once more, and nothing in it can lower an entry. Recorded answers are made by
hand (`tests/fixtures/t07d/`).
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from app.core.ai import pii
from app.core.ai.bedrock import ModelRequestRefused
from app.core.ai.cell import EndpointNotAllowed, ModelNotAllowed
from app.core.ai.kit import InvalidOutput, OutputTruncated, TooLargeForFallback
from app.core.errors import ProcessingPaused
from app.core.packs import default_library
from app.features.pipeline import focus_read
from app.features.pipeline.focus import Word
from app.features.pipeline.focus_read import Item, Read
from tests.support.packs import FIXTURE

pytestmark = pytest.mark.anyio
PACK = default_library().combine(*FIXTURE.codes)
REASONS = tuple(r.key for r in PACK.focus_raise_reasons())
RECORDED = Path(__file__).parents[1] / "fixtures" / "t07d"


def recorded(name: str) -> dict[str, Any]:
    return dict(json.loads((RECORDED / f"{name}.json").read_text())["answer"])


def item(text: str, page: uuid.UUID | None = None) -> Item:
    words = tuple(Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1))
    return Item(uuid.uuid4(), page or uuid.uuid4(), words)


ITEMS = (item("zzone zztwo zzthree"), item("zzfour zzfive"))
CLEAR = Read(ITEMS[0].entry_id, "clear", "zz_low_measure", ("w1", "w2"))
NONE = Read(ITEMS[1].entry_id, "none", None, ())


def checked(items: Sequence[Item], answer: Mapping[str, Any]) -> dict[uuid.UUID, Read]:
    return focus_read.checked(items, answer, REASONS)


class Asked:
    """Answers each ask with the next step of a script, and keeps which entries it was asked about."""

    def __init__(self, *script: Mapping[str, Any] | Exception) -> None:
        self.script, self.items = list(script), list[tuple[uuid.UUID, ...]]()

    async def __call__(self, items: Sequence[Item]) -> Mapping[str, Any]:
        self.items.append(tuple(i.entry_id for i in items))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_a_valid_answer_gives_each_entry_its_grade() -> None:
    assert checked(ITEMS, recorded("valid")) == {CLEAR.entry_id: CLEAR, NONE.entry_id: NONE}


@pytest.mark.parametrize("name", ["wrong_word_ids", "missing_entry", "unknown_reason", "free_text"])
def test_an_entry_answered_wrongly_or_not_at_all_has_no_grade(name: str) -> None:
    """The schema stops an unknown reason or an extra field before this; the check would refuse them too."""
    assert checked(ITEMS, recorded(name)) == {NONE.entry_id: NONE}


@pytest.mark.parametrize(
    "change",
    [
        {"word_ids": []},
        {"reason": None},
        {"word_ids": ["w4"]},  # a word of the page, not of the entry
        {"grade": "certain"},
    ],
    ids=["no words", "no reason", "a word of another entry", "an unknown grade"],
)
def test_a_raise_that_does_not_say_what_it_rests_on_is_refused(change: dict[str, Any]) -> None:
    good = recorded("valid")["entries"][0]
    assert checked(ITEMS[:1], {"entries": [{**good, **change}]}) == {}


def test_an_entry_answered_twice_has_no_grade() -> None:
    first, second = recorded("valid")["entries"]
    assert checked(ITEMS, {"entries": [first, second, {**first, "grade": "none"}]}) == {NONE.entry_id: NONE}


def test_an_answer_that_names_an_entry_it_was_not_given_is_not_used_at_all() -> None:
    answer = recorded("valid")
    answer["entries"].append({"entry": "e3", "grade": "none", "reason": None, "word_ids": []})
    assert checked(ITEMS, answer) == {}


def test_only_the_two_upper_grades_raise_and_a_raise_cannot_say_lowered() -> None:
    may = Read(ITEMS[0].entry_id, "may", "zz_visit", ("w3",))
    for read in (CLEAR, may):
        found = focus_read.raised(read)
        assert found is not None
        assert (found.route, found.reason_key, found.word_ids) == ("ai_read", read.reason_key, read.word_ids)
    assert focus_read.raised(NONE) is None


async def test_what_was_answered_wrongly_is_asked_once_more_and_what_was_right_is_kept() -> None:
    again = {"entries": [recorded("valid")["entries"][0]]}
    ask = Asked(recorded("missing_entry"), again)
    done = await focus_read.read_batch(ask, ITEMS, REASONS)
    assert done.reads == {CLEAR.entry_id: CLEAR, NONE.entry_id: NONE}
    assert ask.items == [(CLEAR.entry_id, NONE.entry_id), (CLEAR.entry_id,)]


async def test_a_second_wrong_answer_leaves_the_entry_without_a_grade_and_is_not_asked_again() -> None:
    wrong = {"entries": recorded("wrong_word_ids")["entries"][:1]}
    ask = Asked(recorded("wrong_word_ids"), wrong)
    done = await focus_read.read_batch(ask, ITEMS, REASONS)
    assert done.reads == {NONE.entry_id: NONE}, "never read as no link"
    assert len(ask.items) == 2 and done.paused is None
    assert done.asked == {CLEAR.entry_id, NONE.entry_id}


async def test_an_entry_was_asked_about_only_when_the_model_was_there_to_answer() -> None:
    wrong = {"entries": recorded("wrong_word_ids")["entries"][:1]}
    busy = ProcessingPaused("service_busy")
    assert (await focus_read.read_batch(Asked(busy), ITEMS, REASONS)).asked == set()
    assert (await focus_read.read_batch(Asked(InvalidOutput()), ITEMS, REASONS)).asked == {i.entry_id for i in ITEMS}
    done = await focus_read.read_batch(Asked(wrong, busy), ITEMS, REASONS)
    assert done.asked == {i.entry_id for i in ITEMS} and done.paused == "service_busy", "the first call was answered"


@pytest.mark.parametrize("failure", [ConnectionError("zz"), TimeoutError(), TooLargeForFallback(2), RuntimeError("zz")])
async def test_a_failure_before_the_model_answered_uses_up_no_try(failure: Exception) -> None:
    done = await focus_read.read_batch(Asked(failure), ITEMS, REASONS)
    assert done.reads == {} and done.asked == set()
    wrong = {"entries": recorded("wrong_word_ids")["entries"][:1]}
    second = await focus_read.read_batch(Asked(wrong, failure), ITEMS, REASONS)
    assert second.asked == {i.entry_id for i in ITEMS}, "the first call was answered"


@pytest.mark.parametrize(
    ("failure", "given_back"),
    [
        (ProcessingPaused("cost_guard"), True),
        (ProcessingPaused("model_unavailable"), True),
        (ProcessingPaused("key_service_unreachable"), True),
        (ModelNotAllowed("zz"), True),
        (EndpointNotAllowed("zz"), True),
        (ProcessingPaused("service_busy"), False),
        (ProcessingPaused("zz_another_reason"), False),
        (ModelRequestRefused("malformed_reply"), False),
        (TooLargeForFallback(2), False),
        (ConnectionError("zz"), False),
        (TimeoutError(), False),
    ],
)
async def test_a_try_is_given_back_only_when_the_request_cannot_have_been_answered(
    failure: Exception, given_back: bool
) -> None:
    ids = {i.entry_id for i in ITEMS}
    assert (await focus_read.read_batch(Asked(failure), ITEMS, REASONS)).unanswered == (ids if given_back else set())
    wrong = {"entries": recorded("wrong_word_ids")["entries"][:1]}
    assert (await focus_read.read_batch(Asked(wrong, failure), ITEMS, REASONS)).unanswered == set(), "one was answered"


NOT_WORDS = {"entries": [{"entry": "e1", "grade": "clear", "reason": REASONS[0], "word_ids": [["w1"]]}]}


@pytest.mark.parametrize("answer", [OutputTruncated(), {"entries": [{"zz": 1}]}, NOT_WORDS])
async def test_an_answer_that_is_cut_off_or_of_no_use_uses_up_a_try(answer: Any) -> None:
    done = await focus_read.read_batch(Asked(answer, answer), ITEMS, REASONS)
    assert done.reads == {} and done.asked == {i.entry_id for i in ITEMS}


async def test_an_answer_the_schema_refused_was_already_asked_twice() -> None:
    ask = Asked(InvalidOutput())
    done = await focus_read.read_batch(ask, ITEMS, REASONS)
    assert done.reads == {} and len(ask.items) == 1 and done.paused is None


async def test_a_model_that_is_not_there_leaves_every_entry_without_a_grade() -> None:
    done = await focus_read.read_batch(Asked(ProcessingPaused("model_unavailable")), ITEMS, REASONS)
    assert done.reads == {} and done.paused == "model_unavailable"


async def test_any_other_failure_leaves_the_entries_without_a_grade_and_stops_nothing() -> None:
    done = await focus_read.read_batch(Asked(RuntimeError("zz")), ITEMS, REASONS)
    assert done.reads == {} and done.paused is None


def test_identifiers_are_taken_out_and_each_word_stays_with_its_id() -> None:
    entry = item("Zzname Zzsurname has zzcough")
    text = focus_read.request_text(
        ["Whether Zzname Zzsurname was seen"],
        [entry],
        lambda raw: str(
            pii.strip(raw, pack=PACK, names=["Zzname Zzsurname"], dates_of_birth=[dt.date(1960, 1, 2)]).text
        ),
    )
    assert "Zzname" not in text and "Zzsurname" not in text
    assert "w3 has\nw4 zzcough" in text
    assert "e1" in text and str(entry.entry_id) not in text


def test_a_batch_holds_whole_entries_up_to_so_many_pages() -> None:
    first, second, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    items = [item("a", first), item("b", first), item("c", second), item("d", third)]
    assert focus_read.batches(items, pages=2) == [items[:3], items[3:]]
    assert focus_read.batches(items, pages=10) == [items]
    many = [item("a", first) for _ in range(focus_read.MAX_ENTRIES + 1)]
    assert [len(b) for b in focus_read.batches(many, pages=10)] == [focus_read.MAX_ENTRIES, 1]
