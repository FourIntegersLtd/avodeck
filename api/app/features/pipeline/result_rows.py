"""Whether a result's name, figure and unit are printed together (rule 2, failure mode F149): pure, no database.

The provenance check finds each value somewhere in the words it cites; it cannot tell that a name comes from one row
of a table and the figure from the next, because a page's words may be stored column by column. So a result (the
pack's result kind and its fields, `MergedPack.focus_rule_facts().results`) is also checked by where its words are
on the picture: name, figure and unit must sit on one printed line or table row of the words the fact cites.

- `Layout(boxes)`: where each word is. Two words share a row when their middles are no further apart, across the
  direction the page's words run in, than half the taller one: a page scanned at an angle still reads by row.
- `check_result(...)`: whether there is a doubt for the expert, and which fields to leave out.

Nothing is put right by guessing: a doubtful result is kept and marked for the expert to check. A word with no place
on the picture (a page typed out by the expert) has no row, so there the name must stand right before the cited words
and the unit right after or in them.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.ai import provenance
from app.core.focus_rules import ResultFields

OTHER_ROW = "other_row"  # the name, the figure and the unit are not printed together
NO_VALUE = "no_value"  # a name and nothing else
_SAME_ROW = 0.5  # of the taller word's height: far less than the space between two lines, more than a raised letter


@dataclass(frozen=True)
class _Place:
    along: float  # position in the direction the words run
    across: float  # position from one line to the next
    height: float


class Layout:
    """Where the page's words are, from their boxes (`x1,y1,...,x4,y4`, from the start of the word's top edge)."""

    def __init__(self, boxes: Iterable[tuple[str, Sequence[float]]]) -> None:
        usable = {w: list(b) for w, b in boxes if len(b) == 8 and math.hypot(b[6] - b[0], b[7] - b[1]) > 0}
        dx = sum(b[2] - b[0] for b in usable.values())
        dy = sum(b[3] - b[1] for b in usable.values())
        length = math.hypot(dx, dy)
        ux, uy = (dx / length, dy / length) if length else (1.0, 0.0)
        self._places: dict[str, _Place] = {}
        for word_id, b in usable.items():
            x, y = sum(b[0::2]) / 4, sum(b[1::2]) / 4
            self._places[word_id] = _Place(
                along=x * ux + y * uy, across=y * ux - x * uy, height=math.hypot(b[6] - b[0], b[7] - b[1])
            )

    def together(self, a: str, b: str) -> bool:
        one, two = self._places.get(a), self._places.get(b)
        if one is None or two is None:
            return a == b
        return abs(one.across - two.across) <= _SAME_ROW * max(one.height, two.height)

    def row(self, word_id: str, live: Iterable[str]) -> list[str]:
        """The live words on `word_id`'s row, in the order they are printed along it."""
        return sorted((w for w in live if self.together(word_id, w)), key=self._along)

    def _along(self, word_id: str) -> float:
        place = self._places.get(word_id)
        return place.along if place else 0.0

    def placed(self, word_id: str) -> bool:
        return word_id in self._places


@dataclass(frozen=True)
class Checked:
    doubt: str | None = None  # why the expert must check it: `OTHER_ROW` or `NO_VALUE`
    leave_out: frozenset[str] = frozenset()  # the fields not printed with the figure: never stored


def _said(fields: Mapping[str, Any], name: str | None) -> str:
    value = fields.get(name) if name else None
    return value.strip() if isinstance(value, str) else ""


def _without(atoms: list[str], part: list[str]) -> list[str]:
    """`atoms` with the first whole run of `part` taken out."""
    for i in range(len(atoms) - len(part) + 1 if part else 0):
        if atoms[i : i + len(part)] == part:
            return atoms[:i] + atoms[i + len(part) :]
    return atoms


def check_result(
    result: ResultFields,
    fields: Mapping[str, Any],
    value: str,
    word_ids: Sequence[str],
    words: Mapping[str, str],
    layout: Layout,
) -> Checked:
    """What is wrong with a result, if anything. `words` are the page's words that are not crossed out, in reading
    order; the fact has already passed the provenance check, so `value` is in the words it cites.

    A result with a figure has all its cited words, its name, its figure and its unit on one row. A finding in words
    ("Normal") may run over several lines: its name is on the row of one of them. A normal range or a flag printed
    elsewhere is left out; it raises no doubt, since a range is often printed under the figure."""
    cited = [w for w in words if w in set(word_ids)]
    name, figure, unit = (_said(fields, f) for f in (result.test, result.value, result.unit))
    stated = provenance.atoms(figure) or _without(
        _without(provenance.atoms(value), provenance.atoms(name)), provenance.atoms(unit)
    )
    if not stated:
        return Checked(NO_VALUE)

    def text(ids: Iterable[str]) -> list[str]:
        return provenance.atoms(" ".join(words[w] for w in ids))

    def printed(what: str, ids: Iterable[str]) -> bool:
        wanted = provenance.atoms(what)
        return not wanted or provenance.contains_whole(text(ids), wanted)

    # The figure itself is in the cited words, wherever else on the page it may also be printed.
    missing: set[str] = {result.value} if figure and not printed(figure, cited) else set()
    numbers = [atom for atom in stated if any(c.isdigit() for c in atom)]
    measured = bool(numbers)
    if not all(layout.placed(w) for w in cited):
        live = list(words)
        first, last = live.index(cited[0]), live.index(cited[-1])
        rows = [live[max(0, first - len(name.split())) : last + 1 + len(unit.split())]]
        whole = True
    elif measured:
        anchor = next((w for w in cited if set(numbers) & set(text([w]))), cited[0])
        rows = [layout.row(anchor, words)]
        whole = all(w in set(rows[0]) for w in cited)
    else:
        rows = [layout.row(w, words) for w in cited]
        whole = True
    around = {result.test: name, result.unit: unit}
    missing |= {f for f, what in around.items() if f and not any(printed(what, row) for row in rows)}
    beside = {f: _said(fields, f) for f in (result.reference_range, result.flag) if f}
    elsewhere = {f for f, what in beside.items() if measured and not any(printed(what, row) for row in rows)}
    if whole and not missing:
        return Checked(leave_out=frozenset(elsewhere))
    if not measured:  # a finding in words under its heading: the name is kept, and the expert checks it
        missing.discard(result.test)
    return Checked(OTHER_ROW, frozenset(missing | elsewhere))
