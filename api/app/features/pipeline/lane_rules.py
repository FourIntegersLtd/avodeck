"""The pack's extraction rules (package P1e) in the shape each lane module reads (decision 0049). One adapter,
used by lane 0, pointing, the sweep, the merge and the router."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.pack_extraction import ExtractionRules


@dataclass(frozen=True)
class LaneRules:
    identity_fields: Mapping[str, Sequence[str]]
    mandatory_fields: Mapping[str, Sequence[str]]
    value_is_not_a_span: Sequence[str]
    span_shapes: Mapping[str, str]
    high_stakes: Sequence[Mapping[str, Any]]  # the router's shape: {kind, sample_rate}
    action_kinds: Sequence[str]
    clause_splitters: Sequence[str]
    sweep: Mapping[str, Mapping[str, Sequence[str]]]
    sweep_terms: Mapping[str, Sequence[str]]  # lane 0's names for two slots of `sweep`
    sweep_not_a_fact: Mapping[str, Sequence[str]]
    context: Mapping[str, Mapping[str, Sequence[str]]]


def adapt(rules: ExtractionRules) -> LaneRules:
    return LaneRules(
        identity_fields=rules.identity_fields,
        mandatory_fields=rules.mandatory_fields,
        value_is_not_a_span=rules.value_is_not_a_span,
        span_shapes=rules.span_shapes,
        high_stakes=tuple({"kind": k, "sample_rate": v} for k, v in rules.high_stakes.items()),
        action_kinds=rules.action_kinds,
        clause_splitters=rules.clause_splitters,
        sweep=rules.sweep,
        sweep_terms=rules.sweep["terms"],
        sweep_not_a_fact=rules.sweep["not_a_fact"],
        context=rules.context,
    )
