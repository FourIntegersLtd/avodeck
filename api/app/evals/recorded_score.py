"""Scoring of a recorded extraction run against the expected facts: recall and precision, blended,
per kind and per lane, and a replay that merges recorded answers in different orders.

Free and offline. Everything returned and printed is a count or a share, never a value or page text
(rule 6). Matching is `live_score.match_facts` (same page and kind, value equal after normalising,
each expected fact once), so there is one matcher.
"""

from __future__ import annotations

import collections
import itertools
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.ai.provenance import atoms
from app.evals.live_score import match_facts

NO_LANE = "none"
MAX_FULL_ORDERS = 120  # 5 answers: every order. More: forward, backward and every rotation.

Fact = Mapping[str, Any]
Merge = Callable[[list[list[Any]]], Sequence[Fact]]


class FactsFileError(Exception):
    """The recorded facts file is missing or not in the agreed shape."""


@dataclass
class Counts:
    matched: int = 0
    missed: int = 0
    extra: int = 0

    @property
    def recall(self) -> float:
        whole = self.matched + self.missed
        return self.matched / whole if whole else 1.0

    @property
    def precision(self) -> float:
        whole = self.matched + self.extra
        return self.matched / whole if whole else 1.0


@dataclass
class Score(Counts):
    by_kind: dict[str, Counts] = field(default_factory=dict)
    by_lane: dict[str, Counts] = field(default_factory=dict)


def load_facts(path: Path) -> tuple[int, list[dict[str, Any]]]:
    """(pages, facts) from the recorded file; `FactsFileError` with a plain message otherwise."""
    try:
        data = json.loads(path.read_text())
    except OSError:
        raise FactsFileError(f"the facts file {path} cannot be read") from None
    except ValueError:
        raise FactsFileError(f"the facts file {path} is not valid JSON") from None
    facts = data.get("facts") if isinstance(data, dict) else None
    pages = data.get("pages") if isinstance(data, dict) else None
    if not isinstance(pages, int) or isinstance(pages, bool) or not isinstance(facts, list):
        raise FactsFileError('the facts file must be {"pages": int, "facts": [...]}')
    for row in facts:
        ok = (
            isinstance(row, dict)
            and isinstance(row.get("page"), int)
            and isinstance(row.get("kind"), str)
            and isinstance(row.get("value"), str)
            and isinstance(row.get("lane"), (str, type(None)))
        )
        if not ok:
            raise FactsFileError("every fact needs an integer page, a text kind and value, and a lane (text or null)")
    return pages, facts


def score(found: Sequence[Fact], truth: Sequence[Fact]) -> Score:
    pairs, missed, extra = match_facts(found, truth)
    out = Score()
    by_kind: dict[str, Counts] = collections.defaultdict(Counts)
    by_lane: dict[str, Counts] = collections.defaultdict(Counts)
    for name, rows in (("matched", [p[0] for p in pairs]), ("extra", extra)):
        for row in rows:
            for counts in (out, by_kind[str(row["kind"])], by_lane[str(row.get("lane") or NO_LANE)]):
                setattr(counts, name, getattr(counts, name) + 1)
    for row in missed:  # a missed fact has no lane: it counts against kinds and the blend only
        for counts in (out, by_kind[str(row["kind"])]):
            counts.missed += 1
    out.by_kind, out.by_lane = dict(by_kind), dict(by_lane)
    return out


def _key(fact: Fact) -> tuple[int, str, tuple[str, ...]]:
    return (int(fact["page"]), str(fact["kind"]), tuple(atoms(str(fact.get("value") or ""))))


def union(answers: list[list[Any]]) -> list[Fact]:
    """The simple merge shipped for tests: every distinct fact from every answer."""
    seen: dict[tuple[int, str, tuple[str, ...]], Fact] = {}
    for answer in answers:
        for fact in answer:
            seen.setdefault(_key(fact), fact)
    return list(seen.values())


def _orders(count: int) -> list[tuple[int, ...]]:
    indexes = list(range(count))
    if count <= 5:
        return list(itertools.permutations(indexes))
    turns = [tuple(indexes[i:] + indexes[:i]) for i in indexes]
    return list(dict.fromkeys(turns + [tuple(reversed(t)) for t in turns]))


def merge_replay(answers_by_page: Mapping[int, Sequence[Sequence[Fact]]], merge: Merge) -> list[int]:
    """Pages whose kept facts differ between orders of the same recorded answers."""
    differing: list[int] = []
    for page, answers in sorted(answers_by_page.items()):
        kept = {frozenset(_key(f) for f in merge([list(answers[i]) for i in order])) for order in _orders(len(answers))}
        if len(kept) > 1:
            differing.append(page)
    return differing
