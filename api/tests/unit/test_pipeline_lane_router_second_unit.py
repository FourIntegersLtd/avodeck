"""Second round of review findings on the router (PR #500): each offered fact counted once, what the sweep's
answers add to the count, and the miss profile giving the router's own answer.

Every name and value is made up. Messages name counts and codes only (rule 6).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.evals import miss_profile, recorded_run
from app.features.pipeline import lane_extract, lane_rules, lanes, merge, occurrences, repo, steplog, sweep_ask
from app.features.pipeline.lane_types import FieldValue, PageWord, PointedFact
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of

pytestmark = pytest.mark.anyio

FIVE = ("Potassium 5.9", "Sodium 140", "Chloride 101", "Calcium 2.4", "Glucose 4.1")
SOUND = [pointed("result", f"p1w{n}", test=f"p1w{n}", value=f"p1w{n + 1}") for n in (1, 3, 5, 7)]
# Refused whole: its record is not on offer.
BAD_GLUCOSE = {**pointed("result", "p1w9", test="p1w9", value="p1w10"), "record_anchor": "p9w999"}
POOR_GLUCOSE = pointed("result", "p1w9", test="p1w9", date="p1w9")  # the date is no date
GOOD_GLUCOSE = pointed("result", "p1w9", test="p1w9", value="p1w10")
UNKNOWN_GLUCOSE = pointed("result", "p1w9", test="p1w9", value="p9w999")


def pack_of() -> Any:
    return default_library().combine(*LAUNCH.codes)


def run_of(monkeypatch: pytest.MonkeyPatch) -> lane_extract._Run:
    pack = pack_of()
    run = object.__new__(lane_extract._Run)
    run.pack, run.rules = pack, lane_rules.adapt(pack.extraction_rules())
    run.date_of = merge.date_reader(pack)
    run.config = LaneSettings(enabled=True, lanes={1: LaneConfig(1, "anthropic.claude-test-v1:0", 5)})
    for name, value in (("ctx", SimpleNamespace(case_id=uuid.uuid4())), ("received", dt.date(2025, 1, 1)),
                        ("paused", None), ("who", SimpleNamespace(dates_of_birth=(), names=()))):  # fmt: skip
        monkeypatch.setattr(run, name, value, raising=False)
    return run


def page_of(run: lane_extract._Run, words: list[PageWord]) -> lane_extract._Page:
    ordered = [(w.word_id, w.text) for w in words]
    loaded = SimpleNamespace(
        ordered=ordered,
        struck={w.word_id for w in words if w.struck},
        masked=SimpleNamespace(restore=lambda a: a),
        texts=dict(ordered),
        stored=[SimpleNamespace(word_id=w.word_id, polygon=list(w.polygon or ())) for w in words],
        size=(10.0, 10.0),
    )
    text = "\n".join(f"{i} {t}" for i, t in ordered)
    found = occurrences.segment(words, run.rules.clause_splitters)
    return lane_extract._Page(uuid.uuid4(), 1, loaded, words, found, text, text, "", [], False)


async def counted(
    monkeypatch: pytest.MonkeyPatch,
    words: list[PageWord],
    facts: list[dict[str, Any]],
    swept: Sequence[dict[str, Any]] = (),
) -> tuple[tuple[int, int], tuple[str, ...]]:
    """The (sound, faulted) counts the router receives for lane 1, and the refusal codes kept for the page. The
    sweep's model answer holds `swept`, each about the region that holds its first cited word."""
    run = run_of(monkeypatch)
    page = page_of(run, words)

    async def asked(lane: int, page: Any, raised: Any) -> Any:
        regions = []
        for fact in swept:
            first = fact["fields"][0]["word_ids"][0]
            region = next((c for c in raised if first in c.word_ids), raised[0])
            regions.append(
                {
                    "candidate_id": region.candidate_id,
                    "has_fact": True,
                    "kind": fact["kind"],
                    "entry_anchor": fact["entry_anchor"],
                    "record_anchor": fact["record_anchor"],
                    "fields": fact["fields"],
                }
            )
        return sweep_ask.read_answer({"regions": regions}, raised, page.words, run.pack), tuple(raised)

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
    await run.lane_on(1, page, {"page_no": 1, "source_type": None, "facts": facts, "entries": []})
    (outcome,) = seen
    return (outcome.facts_sound, outcome.facts_faulted), page.last_codes


# --- item 1: one fact, one count --------------------------------------------------------------------


async def test_a_fact_refused_by_the_page_answer_and_again_by_the_sweep_counts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    got, _ = await counted(monkeypatch, words_of(*FIVE), [*SOUND, BAD_GLUCOSE], [POOR_GLUCOSE])
    assert got == (4, 1)


async def test_a_refused_fact_the_sweep_gets_right_is_sound(monkeypatch: pytest.MonkeyPatch) -> None:
    got, _ = await counted(monkeypatch, words_of(*FIVE), [*SOUND, BAD_GLUCOSE], [GOOD_GLUCOSE])
    assert got == (5, 0)


async def test_another_fact_the_sweep_finds_is_counted_beside_the_refused_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    got, _ = await counted(monkeypatch, words_of(*FIVE), [*SOUND[:3], BAD_GLUCOSE], [SOUND[3]])
    assert got == (4, 1)


# --- item 2: crossed-out words ------------------------------------------------------------------------


def one_crossed(*lines: str) -> list[PageWord]:
    words = words_of(*lines)
    return [replace(words[0], struck=True), *words[1:]]


async def test_a_crossed_out_fact_with_a_refused_field_is_faulted(monkeypatch: pytest.MonkeyPatch) -> None:
    words = words_of("Potassium 5.9", "Sodium 140", struck=(0,))
    fact = pointed("result", "p1w1", test="p1w1", value="p9w999")
    got, _ = await counted(monkeypatch, words, [fact])
    assert got == (0, 1)


async def test_a_fact_of_crossed_out_words_in_a_row_with_a_live_word_is_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    got, _ = await counted(monkeypatch, one_crossed("Potassium 5.9"), [pointed("result", "p1w1", test="p1w1")])
    assert got == (0, 0)


# --- item 3: the sweep's unknown words ------------------------------------------------------------------


@pytest.mark.parametrize("page_facts", [SOUND, [*SOUND, BAD_GLUCOSE]], ids=["new", "refused before"])
async def test_a_sweep_answer_citing_an_unknown_word_is_offered_faulted_and_coded(
    monkeypatch: pytest.MonkeyPatch, page_facts: list[dict[str, Any]]
) -> None:
    got, codes = await counted(monkeypatch, words_of(*FIVE), page_facts, [UNKNOWN_GLUCOSE])
    assert got == (4, 1)
    assert "unknown_word" in codes


# --- item 4: the miss profile's router figures ------------------------------------------------------------


def recorded_words(*lines: str, struck: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    return [
        {"id": w.word_id, "text": w.text, "struck": w.word_id in struck, "conf": 1.0, "polygon": list(w.polygon or ())}
        for w in words_of(*lines)
    ]


def detail_of(words: list[dict[str, Any]], raw: dict[str, Any], stored: list[dict[str, Any]]) -> dict[str, Any]:
    return recorded_run.page_detail(
        pack_of(),
        words=words,
        raws=[raw],
        stored=stored,
        copy=False,
        reason="no_facts",
        unreadable=False,
        handwriting=False,
        dates_of_birth=(),
        received=dt.date(2025, 1, 1),
    )


def signals(detail: dict[str, Any]) -> dict[str, bool | None]:
    probe = {"page": 1, "kind": "result", "value": "zz"}
    return miss_profile.signals_for({"detail": {"1": detail}}, probe, miss_profile.rules_from_pack(pack_of()))


def test_a_recorded_page_read_with_nothing_left_open_is_not_below_the_floor() -> None:
    words = recorded_words("The patient was seen today and nothing at all of note arose during it")
    entry = {"kind": "consultation", "first_word_id": "p1w1", "last_word_id": words[-1]["id"]}
    entry |= {"author_role": None, "specialty": None, "printed_date": None, "date_word_ids": []}
    detail = detail_of(words, {"facts": [], "entries": [entry]}, [])
    assert (detail["entry_share"], detail["open_regions"]) == (1.0, 0)
    assert signals(detail)["coverage_below_floor"] is False


def test_a_recorded_page_with_a_row_and_no_fact_has_an_open_region() -> None:
    detail = detail_of(recorded_words(*FIVE), {"facts": [], "entries": []}, [])
    assert detail["open_regions"] > 0
    assert signals(detail)["coverage_below_floor"] is True


def test_a_fact_is_struck_only_when_every_cited_word_is_crossed_out() -> None:
    raw = {"facts": [{"kind": "result", "value": "hb 120", "word_ids": ["w1", "w2"]}]}
    texts = {"w1": "hb", "w2": "120"}
    (some,) = recorded_run.fact_statuses(raw, texts, {"w1"})
    (every,) = recorded_run.fact_statuses(raw, texts, {"w1", "w2"})
    assert (some["status"], every["status"]) == ("kept", "struck")


def test_the_recorded_detail_holds_the_routers_sound_and_faulted_counts() -> None:
    good = {"kind": "result", "value": "Potassium 5.9", "word_ids": ["p1w1", "p1w2"], "fields": {}}
    good["fields"] = {"test": "Potassium", "value": "5.9"}
    crossed = {"kind": "result", "value": "Sodium 140", "word_ids": ["p1w3", "p1w4"]}
    words = recorded_words("Potassium 5.9", "Sodium 140", struck=("p1w3", "p1w4"))
    (answer,) = detail_of(words, {"facts": [good, crossed], "entries": []}, [])["answers"]
    assert (answer["sound"], answer["faulted"]) == (1, 0)


# --- item 6: the lanes tell `_new_facts` that a fact's words may stand apart ----------------------------


async def test_a_dated_fact_either_side_of_a_crossed_out_word_cites_only_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    words = words_of("12/03/2021", "Potassium wrongly 5.9")
    words[2] = replace(words[2], struck=True)
    run = run_of(monkeypatch)
    page = page_of(run, words)
    fields = {"test": FieldValue("Potassium", ("p1w2",)), "value": FieldValue("5.9", ("p1w4",))}
    page.facts = (PointedFact("result", "p1w2", "p1w2", fields, "Potassium 5.9", ("p1w2", "p1w4"),
                              answer_ids=(str(uuid.uuid4()),)),)  # fmt: skip
    page.models = {page.facts[0].answer_ids[0]: "anthropic.claude-test-v1:0"}

    async def none_held(*args: object) -> list[repo.HeldFact]:
        return []

    monkeypatch.setattr(repo, "held_facts", none_held)
    (stored,), _ = await run.new_facts(None, page)
    assert stored.event_date == dt.date(2021, 3, 12)
    assert stored.word_ids == ["p1w2", "p1w4"]
