"""The AI read of the entries no other search raised (T-07d, decision 0048), without a database or a model.

Identifiers are taken out of the text, a wrong entry costs only itself, and nothing in an answer can lower an entry.
The per-issue contract itself is in `test_pipeline_focus_contract.py`. Recorded answers are made by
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
from app.core.ai.kit import InvalidOutput, TooLargeForFallback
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
IDS = {i.entry_id for i in ITEMS}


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


async def read_batch(ask: Asked) -> focus_read.BatchRead:
    return await focus_read.read_batch(ask, ITEMS, REASONS, 1)


def test_a_valid_recorded_answer_gives_each_entry_its_grade() -> None:
    got = focus_read.checked(ITEMS, recorded("valid"), REASONS, 1)
    clear, none_ = got[ITEMS[0].entry_id], got[ITEMS[1].entry_id]
    assert (clear.grade, clear.reason_key, clear.word_ids) == ("clear", "zz_low_measure", ("w1", "w2"))
    assert (none_.grade, none_.reason_key, none_.word_ids) == ("none", None, ())


@pytest.mark.parametrize("name", ["wrong_word_ids", "unknown_reason", "free_text"])
def test_an_entry_answered_wrongly_has_no_grade(name: str) -> None:
    assert list(focus_read.checked(ITEMS, recorded(name), REASONS, 1)) == [ITEMS[1].entry_id]


def test_only_the_two_upper_grades_raise_and_a_raise_cannot_say_lowered() -> None:
    entry_id = ITEMS[0].entry_id
    for grade in ("clear", "may"):
        found = focus_read.raised(Read(entry_id, grade, "zz_visit", ("w3",)))  # type: ignore[arg-type]
        assert found is not None
        assert (found.route, found.reason_key, found.word_ids) == ("ai_read", "zz_visit", ("w3",))
    for grade in ("none", "cannot_assess"):
        assert focus_read.raised(Read(entry_id, grade, None, ())) is None  # type: ignore[arg-type]


async def test_an_entry_was_asked_about_only_when_the_model_was_there_to_answer() -> None:
    wrong = recorded("wrong_word_ids")
    busy = ProcessingPaused("service_busy")
    assert (await read_batch(Asked(busy))).asked == set()
    assert (await read_batch(Asked(InvalidOutput()))).asked == IDS
    done = await read_batch(Asked(wrong, busy))
    assert done.asked == IDS and done.paused == "service_busy", "the first call was answered"


@pytest.mark.parametrize("failure", [ConnectionError("zz"), TimeoutError(), TooLargeForFallback(2), RuntimeError("zz")])
async def test_a_failure_before_the_model_answered_uses_up_no_try(failure: Exception) -> None:
    done = await read_batch(Asked(failure))
    assert done.reads == {} and done.asked == set() and done.failed == set()
    second = await read_batch(Asked(recorded("wrong_word_ids"), failure))
    assert second.asked == IDS, "the first call was answered"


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
    assert (await read_batch(Asked(failure))).unanswered == (IDS if given_back else set())
    assert (await read_batch(Asked(recorded("wrong_word_ids"), failure))).unanswered == set(), "one was answered"


@pytest.mark.parametrize("answer", [InvalidOutput(), {"results": [{"zz": 1}]}])
async def test_an_answer_that_is_of_no_use_uses_up_a_try(answer: Any) -> None:
    done = await read_batch(Asked(answer, answer))
    assert done.reads == {} and done.asked == IDS and done.failed == IDS


async def test_a_model_that_is_not_there_leaves_every_entry_without_a_grade() -> None:
    done = await read_batch(Asked(ProcessingPaused("model_unavailable")))
    assert done.reads == {} and done.paused == "model_unavailable"


async def test_any_other_failure_leaves_the_entries_without_a_grade_and_stops_nothing() -> None:
    done = await read_batch(Asked(RuntimeError("zz")))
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
