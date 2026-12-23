"""Counting a strict tool schema against the provider's published limits, so that a schema the direct API
would refuse is found by a test and not by a silent fallback on every call."""

from __future__ import annotations

from typing import Any

from app.core.ai import strict


def test_the_published_limits_are_named() -> None:
    assert (strict.MAX_STRICT_TOOLS, strict.MAX_OPTIONAL_PARAMETERS, strict.MAX_UNION_PARAMETERS) == (20, 24, 16)


def test_type_lists_and_any_of_count_as_union_wherever_they_sit() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "required": ["a", "rows"],
        "properties": {
            "a": {"type": ["string", "null"]},
            "b": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "c": {"enum": ["x", None]},  # a closed list is neither a type list nor anyOf
            "rows": {
                "type": "array",
                "items": {"anyOf": [{"type": "object", "properties": {"n": {"type": ["integer", "null"]}}}]},
            },
        },
        "$defs": {"d": {"type": "object", "properties": {"m": {"type": ["string", "null"]}}}},
    }
    counts = strict.strict_limits(schema)
    assert counts.union_parameters == 5
    assert counts.optional_parameters == 2 + 1 + 1  # b and c; n; m
    assert counts.within_limits


def test_property_names_and_listed_values_are_not_read_as_keywords() -> None:
    schema = {
        "type": "object",
        "required": ["type", "anyOf"],
        "properties": {"type": {"type": "string"}, "anyOf": {"enum": [["a", "b"]]}},
    }
    assert strict.strict_limits(schema).union_parameters == 0


def test_over_either_limit_is_not_within_limits() -> None:
    many = {f"p{i}": {"type": ["string", "null"]} for i in range(17)}
    assert not strict.strict_limits({"type": "object", "required": list(many), "properties": many}).within_limits
    optional = {f"p{i}": {"type": "string"} for i in range(25)}
    assert not strict.strict_limits({"type": "object", "properties": optional}).within_limits
