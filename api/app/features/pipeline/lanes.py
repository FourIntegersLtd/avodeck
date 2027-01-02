"""The lane router (decision 0049): does a page's answer stand, or go to a stronger model? Pure.

It sees only counts and codes, never page text. Each reason that fired is reported with its group:
`check_failure` and `sweep` mean regions may still be open; `risk` and `qa` ask for a second look at an answer
that passed. An escalation never replaces the first answer: the answers are merged (ADR 0049 rule 4).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from app.core.config import LaneSettings
from app.features.pipeline.coverage import LIGHT_REASONS, MIN_COVERAGE
from app.features.pipeline.lane_types import RegionReason

FIRST_LANE = 1
PICTURE_LANE = 3  # reads the page picture, so only as a masked image (rule 7), and only for handwriting

Action = Literal["accept", "escalate", "stop"]
Group = Literal["check_failure", "risk", "qa", "sweep"]
Sampler = Callable[[str, float], bool]  # (purpose, rate)


class RouterRules(Protocol):
    """The slot of the pack's extraction rules (package P1e) that the router reads."""

    @property
    def high_stakes(self) -> Sequence[Mapping[str, Any]]: ...  # each: kind, sample_rate


@dataclass(frozen=True)
class HashSampler:
    """The same case, page and version always give the same choice; each purpose is drawn on its own."""

    case_id: str
    page_id: str
    version: str

    def __call__(self, purpose: str, rate: float) -> bool:
        key = "\x1f".join((self.version, purpose, self.case_id, self.page_id))
        draw = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")
        return draw < rate * 2**64


@dataclass(frozen=True)
class LaneOutcome:
    """What one lane's answer for one page came to. Counts and codes only."""

    lane: int
    facts_sound: int = 0  # facts the lane offered that nothing was wrong with
    facts_faulted: int = 0  # refused, missing a refused field, or incomplete: each offered fact once
    coverage_reason: str | None = None  # a code from `coverage.py`
    entry_share: float = 0.0  # the share of the page's countable words inside an entry
    unresolved_regions: int = 0
    candidates: int = 0  # regions the sweep found on the page
    candidate_kinds: frozenset[str] = frozenset()
    fact_kinds: frozenset[str] = frozenset()
    page_refused: bool = False  # the model would not answer
    truncated: bool = False
    schema_invalid: bool = False
    provider_failed: bool = False  # still failing after retries
    handwriting: bool = False


@dataclass(frozen=True)
class Reason:
    code: str
    group: Group


@dataclass(frozen=True)
class Decision:
    action: Action
    reasons: tuple[Reason, ...] = ()
    next_lane: int | None = None
    blind: bool = False  # the next lane is not shown the first answer
    needs_masked_image: bool = False
    region_reason: RegionReason | None = None  # for the page's open regions, when it stops
    replaces_answer: bool = False  # always: a later answer is merged, never put in place of the first


def over_rejected_share(sound: int, faulted: int, limit: float) -> bool:
    """Whether the faulted facts are more than `limit` of those offered."""
    offered = sound + faulted
    return offered > 0 and faulted / offered > limit


def coverage_failed(reason: str | None, entry_share: float, unresolved_regions: int) -> bool:
    """Whether the page's coverage reason is a failed check. A page that was read and holds no fact is not a
    failure: its entries cover it and nothing is left open."""
    read_and_empty = reason == "no_facts" and entry_share >= MIN_COVERAGE and not unresolved_regions
    return reason not in (None, *LIGHT_REASONS) and not read_and_empty


def _checks(outcome: LaneOutcome, config: LaneSettings) -> list[Reason]:
    failed = {
        "rejected_share": over_rejected_share(outcome.facts_sound, outcome.facts_faulted, config.max_rejected_share),
        "coverage": coverage_failed(outcome.coverage_reason, outcome.entry_share, outcome.unresolved_regions),
        "refused_with_candidates": outcome.page_refused and outcome.candidates > 0,
        "truncated": outcome.truncated,
        "schema": outcome.schema_invalid,
        "provider_error": outcome.provider_failed,
    }
    found = [Reason(code, "check_failure") for code, fired in failed.items() if fired]
    if outcome.unresolved_regions > config.max_unresolved_regions:
        found.append(Reason("unresolved", "sweep"))
    return found


def _second_look(
    outcome: LaneOutcome, config: LaneSettings, rules: RouterRules, sampler: Sampler, *, passed: bool
) -> list[Reason]:
    """The risk list and the blind sample, for first-lane answers only. The sample is of pages that passed."""
    if outcome.lane != FIRST_LANE:
        return []
    found: list[Reason] = []
    seen = outcome.fact_kinds | outcome.candidate_kinds  # the candidates catch what the lane missed
    rate = max((float(r["sample_rate"]) for r in rules.high_stakes if r["kind"] in seen), default=0.0)
    if sampler("risk", rate):
        found.append(Reason("risk", "risk"))
    if passed and sampler("qa", config.qa_sample_rate):
        found.append(Reason("qa_sample", "qa"))
    return found


def decide(outcome: LaneOutcome, config: LaneSettings, rules: RouterRules, sampler: Sampler) -> Decision:
    failed = _checks(outcome, config)
    reasons = (*failed, *_second_look(outcome, config, rules, sampler, passed=not failed))
    if not reasons:
        return Decision("accept")
    # The picture lane takes only a handwriting page that failed a check; absent lanes are skipped.
    stronger = (
        lane
        for lane in sorted(config.lanes)
        if lane > outcome.lane and (lane != PICTURE_LANE or (outcome.handwriting and bool(failed)))
    )
    next_lane = next(stronger, None)
    if next_lane is None:
        if failed:
            return Decision("stop", reasons, region_reason="unresolved_after_escalation")
        return Decision("accept", reasons)
    return Decision(
        "escalate",
        reasons,
        next_lane,
        blind=any(reason.group == "qa" for reason in reasons),
        needs_masked_image=next_lane == PICTURE_LANE,
    )
