"""First round of review findings on the router (PR #500): what it counts for each fact a lane offered.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.features.pipeline import lane_extract, lane_rules, lanes, merge, occurrences, steplog, sweep_ask
from app.features.pipeline.lane_types import PageWord
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio


def words_of(*lines: str, struck: tuple[int, ...] = ()) -> list[PageWord]:
    """Words `p1w1`… laid out one line below another; `struck` names crossed-out lines."""
    found: list[PageWord] = []
    for row, line in enumerate(lines):
        y = 1.0 + row * 0.5
        for column, text in enumerate(line.split()):
            x = 1.0 + column * 1.5
            box = (x, y, x + 1.0, y, x + 1.0, y + 0.2, x, y + 0.2)
            found.append(PageWord(f"p1w{len(found) + 1}", text, box, 0.99, False, row in struck))
    return found


def pointed(kind: str, anchor: str, **fields: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "clinician_role": None,
        "entry_anchor": anchor,
        "record_anchor": anchor,
        "fields": [{"name": name, "word_ids": ids.split()} for name, ids in fields.items()],
    }


async def received(
    monkeypatch: pytest.MonkeyPatch,
    words: list[PageWord],
    facts: list[dict[str, Any]],
    named: frozenset[str] = frozenset(),
) -> tuple[int, int]:
    """The sound and faulted counts the router receives for lane 1's answer."""
    pack = default_library().combine(*LAUNCH.codes)
    run = object.__new__(lane_extract._Run)
    run.pack, run.rules = pack, lane_rules.adapt(pack.extraction_rules())
    run.date_of = merge.date_reader(pack)
    run.config = LaneSettings(enabled=True, lanes={1: LaneConfig(1, "anthropic.claude-test-v1:0", 5)})
    for name, value in (("ctx", SimpleNamespace(case_id=uuid.uuid4())), ("received", None), ("paused", None),
                        ("who", SimpleNamespace(dates_of_birth=()))):  # fmt: skip
        monkeypatch.setattr(run, name, value, raising=False)

    async def asked(*args: object) -> Any:
        return sweep_ask.SweepAnswer((), (), 0), ()

    @asynccontextmanager
    async def step(*args: object) -> Any:
        yield SimpleNamespace()

    seen: list[lanes.LaneOutcome] = []
    decide = lanes.decide

    def watched(outcome: lanes.LaneOutcome, *args: Any) -> lanes.Decision:
        seen.append(outcome)
        return decide(outcome, *args)

    monkeypatch.setattr(run, "ask_regions", asked)
    monkeypatch.setattr(steplog, "timed_step", step)
    monkeypatch.setattr(lanes, "decide", watched)
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    ordered = [(w.word_id, w.text) for w in words]
    loaded = SimpleNamespace(
        ordered=ordered, struck={w.word_id for w in words if w.struck}, masked=SimpleNamespace(restore=lambda a: a)
    )
    text = "\n".join(f"{i} {t}" for i, t in ordered)
    found = occurrences.segment(words, run.rules.clause_splitters)
    page = lane_extract._Page(uuid.uuid4(), 1, loaded, words, found, text, text, "", [], False, named=named)
    await run.lane_on(1, page, {"page_no": 1, "source_type": None, "facts": facts, "entries": []})
    (outcome,) = seen
    return outcome.facts_sound, outcome.facts_faulted


NAMED = frozenset({"p1w1"})
NAME_LINE = ("Pemberton 500mg",)


async def test_a_fact_with_a_refused_field_that_is_then_removed_as_a_name_is_faulted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fact = pointed("prescription", "p1w1", drug="p1w1", dose="p9w999")
    assert await received(monkeypatch, words_of(*NAME_LINE), [fact], NAMED) == (0, 1)


async def test_an_incomplete_fact_that_is_then_removed_as_a_name_is_faulted(monkeypatch: pytest.MonkeyPatch) -> None:
    fact = pointed("result", "p1w1", test="p1w1")
    assert await received(monkeypatch, words_of(*NAME_LINE), [fact], NAMED) == (0, 1)


async def test_a_fact_removed_only_because_it_is_a_name_is_not_faulted(monkeypatch: pytest.MonkeyPatch) -> None:
    fact = pointed("prescription", "p1w1", drug="p1w1")
    assert await received(monkeypatch, words_of(*NAME_LINE), [fact], NAMED) == (1, 0)


async def test_a_fact_that_lost_a_field_and_is_incomplete_is_counted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9", "Sodium 140")
    both = pointed("result", "p1w1", test="p1w1", value="p9w999")
    good = pointed("result", "p1w3", test="p1w3", value="p1w4")
    assert await received(monkeypatch, words, [both, good]) == (1, 1)


async def test_facts_of_crossed_out_words_are_not_in_the_offered_count(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = ("Potassium 5.9", "Sodium 140", "Chloride 101", "Calcium 2.4", "Glucose 4.1")
    words = words_of(*lines, struck=(1, 2, 3, 4))
    refused = {**pointed("result", "p1w1", test="p1w1", value="p1w2"), "record_anchor": "p9w999"}
    crossed = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}") for n in (3, 5, 7, 9)]
    assert await received(monkeypatch, words, [refused, *crossed]) == (0, 1)


async def test_a_refused_fact_of_crossed_out_words_is_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9", "Sodium 140", struck=(1,))
    good = pointed("result", "p1w1", test="p1w1", value="p1w2")
    refused = {**pointed("result", "p1w3", test="p1w3", value="p1w4"), "record_anchor": "p9w999"}
    assert await received(monkeypatch, words, [good, refused]) == (1, 0)
