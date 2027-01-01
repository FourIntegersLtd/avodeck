"""Shapes shared by the lane modules (decision 0049). Word IDs are those of one page."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

RegionReason = Literal["no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"]


@dataclass(frozen=True)
class PageWord:
    word_id: str
    text: str
    polygon: tuple[float, ...] | None = None
    confidence: float | None = None
    handwritten: bool = False
    struck: bool = False


@dataclass(frozen=True)
class Occurrence:
    """A table row, a line or a clause. `occurrence_id` is its first word's ID."""

    occurrence_id: str
    kind: Literal["row", "line", "clause"]
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class FieldValue:
    value: str | bool
    word_ids: tuple[str, ...]
    alternates: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class PointedFact:
    """A fact whose values the server built from the cited words."""

    kind: str
    entry_anchor: str
    occurrence_id: str
    fields: Mapping[str, FieldValue]
    value: str
    word_ids: tuple[str, ...]
    clinician_role: str | None = None
    answer_ids: tuple[str, ...] = ()
    incomplete: bool = False
    field_refused: bool = False  # a field it was offered with was refused
    conflicts: Mapping[str, tuple[FieldValue, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    """A region that looks like a fact and is cited by none."""

    candidate_id: str
    classes: tuple[str, ...]
    kinds: tuple[str, ...]
    word_ids: tuple[str, ...]
    occurrence_id: str | None = None
    context: Mapping[str, str] = field(default_factory=dict)
    check: str | None = None
    rank: float = 0.0


@dataclass(frozen=True)
class UnresolvedRegion:
    word_ids: tuple[str, ...]
    reason: RegionReason
