"""The lane router (decision 0049): counts and codes in, accept, escalate or stop out."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from app.core import packs
from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.features.pipeline import lane_rules, lanes, occurrences, point
from app.features.pipeline.lane_types import PageWord
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT


@dataclass(frozen=True)
class Rules:
    high_stakes: Sequence[Mapping[str, Any]] = field(
        default_factory=lambda: ({"kind": "prescription", "sample_rate": 1.0},)
    )


def settings(*present: int, qa: float = 0.0) -> LaneSettings:
    found = {n: LaneConfig(lane=n, model_id=f"anthropic.zz-lane-{n}", output_burndown=5) for n in present or (1, 2)}
    return LaneSettings(enabled=True, lanes=found, qa_sample_rate=qa)


def outcome(**changes: Any) -> lanes.LaneOutcome:
    return replace(lanes.LaneOutcome(lane=1, facts_sound=8), **changes)


SAMPLER = lanes.HashSampler(case_id="case-a", page_id="page-1", version="v1")


def decide(found: lanes.LaneOutcome, config: LaneSettings | None = None, rules: Rules | None = None) -> lanes.Decision:
    return lanes.decide(found, config or settings(), rules or Rules(), SAMPLER)


def codes(decision: lanes.Decision) -> list[tuple[str, str]]:
    return [(r.code, r.group) for r in decision.reasons]


def test_a_clean_page_is_accepted() -> None:
    decision = decide(outcome())
    assert (decision.action, decision.next_lane, decision.reasons) == ("accept", None, ())
    assert not decision.blind and not decision.needs_masked_image and decision.region_reason is None


@pytest.mark.parametrize(("refused", "action"), [(1, "accept"), (2, "accept"), (3, "escalate")])
def test_the_rejected_share_below_at_and_above_its_limit(refused: int, action: str) -> None:
    decision = decide(outcome(facts_sound=10 - refused, facts_faulted=refused))
    assert decision.action == action
    assert codes(decision) == ([("rejected_share", "check_failure")] if action == "escalate" else [])


@pytest.mark.parametrize(("regions", "action"), [(2, "accept"), (3, "accept"), (4, "escalate")])
def test_unresolved_regions_below_at_and_above_their_limit(regions: int, action: str) -> None:
    decision = decide(outcome(unresolved_regions=regions))
    assert decision.action == action
    assert codes(decision) == ([("unresolved", "sweep")] if action == "escalate" else [])


@pytest.mark.parametrize("reason", ["no_facts", "low_coverage", "low_entry_coverage", "not_in_words"])
def test_a_coverage_reason_escalates(reason: str) -> None:
    assert codes(decide(outcome(coverage_reason=reason))) == [("coverage", "check_failure")]


def test_a_short_page_with_few_words_is_not_a_failed_check() -> None:
    assert decide(outcome(coverage_reason="few_words")).action == "accept"


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"truncated": True}, "truncated"),
        ({"schema_invalid": True}, "schema"),
        ({"provider_failed": True}, "provider_error"),
        ({"page_refused": True, "candidates": 2}, "refused_with_candidates"),
    ],
)
def test_a_broken_answer_escalates(changes: dict[str, Any], code: str) -> None:
    decision = decide(outcome(**changes))
    assert (decision.action, decision.next_lane) == ("escalate", 2)
    assert codes(decision) == [(code, "check_failure")]


def test_a_refusal_of_a_page_with_no_candidates_stands() -> None:
    assert decide(outcome(page_refused=True)).action == "accept"


@pytest.mark.parametrize("seen", ["fact_kinds", "candidate_kinds"])
def test_a_high_stakes_kind_trips_the_risk_list(seen: str) -> None:
    decision = decide(outcome(**{seen: frozenset({"prescription"})}))
    assert codes(decision) == [("risk", "risk")]
    assert decision.next_lane == 2 and not decision.blind


def test_a_missed_prescription_still_trips_the_risk_list() -> None:
    found = outcome(fact_kinds=frozenset({"result"}), candidate_kinds=frozenset({"prescription"}), candidates=1)
    assert ("risk", "risk") in codes(decide(found))


def test_the_risk_list_uses_the_pack_rate() -> None:
    never = Rules(high_stakes=({"kind": "prescription", "sample_rate": 0.0},))
    assert decide(outcome(fact_kinds=frozenset({"prescription"})), rules=never).action == "accept"


def test_sampling_repeats_for_the_same_page() -> None:
    pages = [lanes.HashSampler("case-a", f"page-{n}", "v1") for n in range(2_000)]
    again = [lanes.HashSampler("case-a", f"page-{n}", "v1") for n in range(2_000)]
    first = [s("qa", 0.1) for s in pages]
    assert first == [s("qa", 0.1) for s in again]
    assert 120 < sum(first) < 280
    assert first != [lanes.HashSampler("case-a", f"page-{n}", "v2")("qa", 0.1) for n in range(2_000)]
    assert first != [s("risk", 0.1) for s in pages]
    assert not any(s("qa", 0.0) for s in pages) and all(s("qa", 1.0) for s in pages)


def test_a_blind_sample_never_replaces_the_answer() -> None:
    decision = decide(outcome(), settings(qa=1.0))
    assert (decision.action, decision.next_lane) == ("escalate", 2)
    assert codes(decision) == [("qa_sample", "qa")]
    assert decision.blind and not decision.replaces_answer
    assert decision.region_reason is None


def test_only_a_page_that_passed_every_check_is_sampled() -> None:
    decision = decide(outcome(truncated=True), settings(qa=1.0))
    assert codes(decision) == [("truncated", "check_failure")] and not decision.blind


def test_only_the_first_lane_is_sampled_or_risk_listed() -> None:
    found = outcome(lane=2, fact_kinds=frozenset({"prescription"}))
    assert decide(found, settings(1, 2, 3, qa=1.0)).action == "accept"


def test_all_reasons_are_reported_not_only_the_first() -> None:
    found = outcome(
        facts_sound=1,
        facts_faulted=9,
        coverage_reason="low_coverage",
        unresolved_regions=9,
        candidate_kinds=frozenset({"prescription"}),
        truncated=True,
        schema_invalid=True,
    )
    assert [code for code, _ in codes(decide(found))] == [
        "rejected_share",
        "coverage",
        "truncated",
        "schema",
        "unresolved",
        "risk",
    ]


def test_an_absent_lane_is_skipped() -> None:
    assert decide(outcome(truncated=True, handwriting=True), settings(1, 3)).next_lane == 3


def test_lane_three_needs_handwriting_and_a_masked_image() -> None:
    found = outcome(lane=2, truncated=True)
    handwritten = replace(found, handwriting=True)
    decision = decide(handwritten, settings(1, 2, 3))
    assert (decision.next_lane, decision.needs_masked_image) == (3, True)
    assert decide(found, settings(1, 2, 3)).action == "stop"
    assert decide(handwritten, settings(1, 2)).action == "stop"
    to_two = decide(outcome(truncated=True, handwriting=True), settings(1, 2, 3))
    assert (to_two.next_lane, to_two.needs_masked_image) == (2, False)


@pytest.mark.parametrize("lane", [2, 3])
def test_with_nothing_stronger_left_the_page_stops(lane: int) -> None:
    decision = decide(outcome(lane=lane, unresolved_regions=9))
    assert (decision.action, decision.next_lane) == ("stop", None)
    assert decision.region_reason == "unresolved_after_escalation"


def test_a_page_that_passed_with_nowhere_to_send_a_second_look_is_accepted() -> None:
    decision = decide(outcome(fact_kinds=frozenset({"prescription"})), settings(1, qa=1.0))
    assert (decision.action, decision.next_lane, decision.blind) == ("accept", None, False)


def test_it_runs_under_the_fixture_pack() -> None:
    merged = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*FIXTURE.codes)
    kind = str(merged.fact_kinds()[0]["key"])
    rules = Rules(high_stakes=({"kind": kind, "sample_rate": 1.0},))
    decision = decide(outcome(fact_kinds=frozenset({kind})), rules=rules)
    assert codes(decision) == [("risk", "risk")]


@pytest.mark.parametrize(("refused", "action"), [(20, "accept"), (21, "escalate")])
def test_a_rejected_share_of_exactly_the_limit_passes_and_just_over_does_not(refused: int, action: str) -> None:
    assert decide(outcome(facts_sound=100 - refused, facts_faulted=refused)).action == action


def test_a_fact_refused_twice_is_counted_once() -> None:
    words = [
        PageWord(f"w{n}", text, (x, 1.0, x + 0.5, 1.0, x + 0.5, 1.1, x, 1.1))
        for n, (x, text) in enumerate([(1.0, "Amoxicillin"), (2.0, "500mg")], 1)
    ]
    fields = [{"name": "drug", "word_ids": ["w1"]}, {"name": "dose", "word_ids": ["w9"]},
              {"name": "date", "word_ids": ["w8"]}]  # fmt: skip
    fact = {"kind": "prescription", "clinician_role": None, "entry_anchor": "w1", "record_anchor": "w1"}
    answer = {"facts": [{**fact, "fields": fields}, {**fact, "record_anchor": "w9", "fields": fields}]}
    pack = default_library().combine(*LAUNCH.codes)
    rules = lane_rules.adapt(pack.extraction_rules())
    found = occurrences.segment(words, ())
    result = point.read_page(answer, words, found, pack, rules, "answer-1")
    assert result.refused == 3  # two fields of the first fact, and the whole of the second
    assert (result.refused_whole, [f.field_refused for f in result.facts]) == (1, [True])


@pytest.mark.parametrize(
    ("share", "open_regions", "action"),
    [(1.0, 0, "accept"), (0.5, 0, "accept"), (1.0, 1, "escalate"), (1 / 3, 0, "escalate")],
)
def test_no_facts_fails_only_a_page_not_read(share: float, open_regions: int, action: str) -> None:
    found = outcome(facts_sound=0, coverage_reason="no_facts", entry_share=share, unresolved_regions=open_regions)
    decision = decide(found)
    assert decision.action == action
    assert codes(decision) == ([("coverage", "check_failure")] if action == "escalate" else [])


def test_low_coverage_still_escalates_a_page_with_whole_entries() -> None:
    assert decide(outcome(coverage_reason="low_coverage", entry_share=1.0)).action == "escalate"
