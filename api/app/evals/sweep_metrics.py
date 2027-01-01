"""The recall sweep's measures (decision 0049 rule 3), per fact kind: pure, no files and no page text.

A measure with nothing to divide by is None. Detector precision comes only from candidates a person has
adjudicated; the share a model confirmed is reported apart and never stands in for it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, get_args

UNASSIGNED = "unassigned"
Disposition = Literal["fact_found", "no_fact", "illegible", "duplicate_or_struck", "limitation"]


@dataclass(frozen=True)
class Miss:
    """One adjudicated miss from the frozen set."""

    kind: str
    flagged: bool  # the sweep listed it as a candidate
    recovered: bool  # ended as a correct, provenance-passing fact from a sweep call
    annotation_error: bool = False  # the frozen set is wrong about it: left out of every measure


@dataclass(frozen=True)
class Judged:
    """One candidate: what an adjudicator said (None where nobody has), and what the lane said when asked."""

    kind: str | None  # None: the candidate signals no one kind (a date, low confidence, a heading's value)
    real: bool | None
    asked: bool
    confirmed: bool
    annotation_error: bool = False


@dataclass(frozen=True)
class Region:
    """One region the sweep left for a lane or the expert, and how it ended."""

    kind: str
    disposition: Disposition


@dataclass(frozen=True)
class KindMeasures:
    sweep_recall: float | None
    detector_precision: float | None
    confirmation_rate: float | None
    sweep_recovery: float | None
    unresolved_per_1000_pages: dict[str, float] | None


@dataclass(frozen=True)
class SweepReport:
    per_kind: dict[str, KindMeasures]
    all_kinds: KindMeasures
    annotation_errors: int


def _share(flags: Iterable[bool]) -> float | None:
    seen = list(flags)
    return sum(seen) / len(seen) if seen else None


def measure(
    *, misses: Sequence[Miss], candidates: Sequence[Judged], regions: Sequence[Region], pages: int
) -> SweepReport:
    errors = sum(x.annotation_error for x in misses) + sum(x.annotation_error for x in candidates)
    misses = [m for m in misses if not m.annotation_error]
    candidates = [c for c in candidates if not c.annotation_error]

    def of(missed: Sequence[Miss], judged: Sequence[Judged], left: Sequence[Disposition]) -> KindMeasures:
        return KindMeasures(
            sweep_recall=_share(m.flagged for m in missed),
            detector_precision=_share(c.real for c in judged if c.real is not None),
            confirmation_rate=_share(c.confirmed for c in judged if c.asked),
            sweep_recovery=_share(m.recovered for m in missed),
            unresolved_per_1000_pages=(
                {d: left.count(d) * 1000 / pages for d in get_args(Disposition)} if pages else None
            ),
        )

    kinds = sorted({x.kind or UNASSIGNED for group in (misses, candidates, regions) for x in group})
    per_kind = {
        kind: of(
            [m for m in misses if m.kind == kind],
            [c for c in candidates if (c.kind or UNASSIGNED) == kind],
            [r.disposition for r in regions if r.kind == kind],
        )
        for kind in kinds
    }
    return SweepReport(per_kind, of(misses, candidates, [r.disposition for r in regions]), errors)
