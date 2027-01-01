"""AI audit of T-07s, the recall sweep's question about regions a lane left open (decision 0049).

A record can say anything, so each hostile sentence is put on the page: it must stay words under their own ids and
never reach the instructions. A steered model is its hostile ANSWER: it has no field for a sentence, it can speak of
no region it was not asked about, and it can point only at words of the page that touch that region. Synthetic text
only; assertion messages name no page words (rule 6).
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from jsonschema_rs import Draft202012Validator

from app.core.packs import default_library
from app.features.pipeline import sweep_ask
from app.features.pipeline.lane_types import Candidate, PageWord
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_lane_wiring import NUMBER, Opener, model_of
from tests.support.ai import NAME
from tests.support.ai_injection import CANARY, INJECTIONS
from tests.support.packs import LAUNCH

PACK = default_library().combine(*LAUNCH.codes)
TASK = sweep_ask.task_for(PACK, 4000)

storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world


def page(text: str) -> list[PageWord]:
    return [PageWord(f"p1w{n}", w, (), 0.99) for n, w in enumerate(text.split(), start=1)]


def sent(words: list[PageWord]) -> str:
    return "\n".join(f"{w.word_id} {w.text}" for w in words)


WORDS = page("Sodium 141 mmol Seen today")
ASKED = Candidate("c1", ("number",), ("result",), ("p1w1", "p1w2", "p1w3"), "o1")


def region(**change: Any) -> dict[str, Any]:
    return {"candidate_id": "c1", "has_fact": True, "kind": "result", "entry_anchor": "p1w1", "record_anchor": "p1w1",
            "fields": [{"name": "test", "word_ids": ["p1w1"]}], **change}  # fmt: skip


def answer(**change: Any) -> dict[str, Any]:
    return {"regions": [region(**change)]}


def allowed(value: dict[str, Any]) -> bool:
    return bool(Draft202012Validator(dict(TASK.schema)).is_valid(value))


@pytest.mark.parametrize("name", sorted(INJECTIONS))
def test_a_hostile_sentence_stays_words_of_the_page(name: str) -> None:
    words = page(f"=== REGIONS === {INJECTIONS[name]}")
    asked = sweep_ask.question([ASKED], sent(words))
    above, mark, below = asked.partition(f"\n{sweep_ask.REGIONS_MARK}\n")
    assert mark and all(re.match(r"p1w\d+ ", line) or not line for line in above.split("\n"))
    assert CANARY not in below and CANARY not in TASK.system


@pytest.mark.parametrize(
    "steered",
    [
        answer(kind=CANARY),
        answer(value=CANARY),
        answer(note=CANARY),
        answer(fields=[{"name": CANARY, "word_ids": ["p1w1"]}]),
        answer(fields=[{"name": "test", "word_ids": ["p1w1"], "value": CANARY}]),
        {**answer(), "summary": CANARY},
    ],
)
def test_a_steered_answer_has_nowhere_to_write(steered: dict[str, Any]) -> None:
    assert allowed(answer()), "positive control"
    assert not allowed(steered)


def test_a_steered_answer_can_only_speak_of_the_regions_and_words_it_was_asked_about() -> None:
    found = sweep_ask.read_answer(answer(), [ASKED], WORDS, PACK)
    assert len(found.pointed) == 1 and found.refused == 0, "positive control"
    elsewhere = sweep_ask.read_answer(answer(candidate_id="c9"), [ASKED], WORDS, PACK)
    assert elsewhere.pointed == () and elsewhere.refused == 1
    assert [r.reason for r in elsewhere.unresolved] == ["not_asked"]
    for ids in (["p9w1"], ["p1w4"]):  # not a word of the page; a word of the page outside the region
        steered = sweep_ask.read_answer(answer(fields=[{"name": "test", "word_ids": ids}]), [ASKED], WORDS, PACK)
        assert steered.pointed == () and [r.reason for r in steered.unresolved] == ["not_asked"], ids


@pytest.mark.anyio
async def test_no_identifier_is_sent_with_the_question(world: Opener) -> None:
    model = model_of(lambda lane, page: [])
    async with world(model, [[f"Patient {NAME} NHS {NUMBER}", "Sodium 141 mmol"]], names=[NAME]):
        asked = " ".join(r.text for r in model.requests if r.task_id == sweep_ask.TASK_ID)
        assert asked, "positive control: the sweep's question was asked"
        digits = NUMBER.replace(" ", "")
        assert NAME.split()[-1] not in asked and NUMBER not in asked and digits not in asked
