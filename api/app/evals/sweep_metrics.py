"""The recall sweep's measures (decision 0049 rule 3), per fact kind: pure, no files and no page text.

A measure with nothing to divide by is None. Detector precision comes only from candidates a person has
adjudicated; the share a model confirmed is reported apart and never stands in for it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, get_args

Disposition = Literal["fact_found", "no_fact", "illegible", "duplicate_or_struck", "limitation"]


@dataclass(frozen=True)
class Miss:
    """One adjudicated miss from the frozen set."""

    kind: str
    flagged: bool  # the sweep listed it as a candidate
    recovered: bool  # ended as a correct, provenance-passing fact from a sweep call


@dataclass(frozen=True)
class Judged:
    """One candidate: what an adjudicator said (None where nobody has), and what the lane said when asked."""

    kind: str
    real: bool | None
    asked: bool
    confirmed: bool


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


def _share(flags: Iterable[bool]) -> float | None:
    seen = list(flags)
    return sum(seen) / len(seen) if seen else None


def measure(
    *, misses: Sequence[Miss], candidates: Sequence[Judged], regions: Sequence[Region], pages: int
) -> SweepReport:
    kinds = sorted({x.kind for group in (misses, candidates, regions) for x in group})
    per_kind: dict[str, KindMeasures] = {}
    for kind in kinds:
        missed = [m for m in misses if m.kind == kind]
        judged = [c for c in candidates if c.kind == kind]
        left = [r.disposition for r in regions if r.kind == kind]
        per_kind[kind] = KindMeasures(
            sweep_recall=_share(m.flagged for m in missed),
            detector_precision=_share(c.real for c in judged if c.real is not None),
            confirmation_rate=_share(c.confirmed for c in judged if c.asked),
            sweep_recovery=_share(m.recovered for m in missed),
            unresolved_per_1000_pages=(
                {d: left.count(d) * 1000 / pages for d in get_args(Disposition)} if pages else None
            ),
        )
    return SweepReport(per_kind)
