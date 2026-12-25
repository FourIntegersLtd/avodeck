"""Whether a result's name, figure and unit are printed together (rule 2, failure mode F149): pure, no database.

The provenance check finds each value somewhere in the words it cites; it cannot tell that a name comes from one row
of a table and the figure from the next, because a page's words may be stored column by column. So a result (the
pack's result kind and its fields, `MergedPack.focus_rule_facts().results`) is also checked by where its words are
on the picture: name, figure and unit must sit on one printed line or table row of the words the fact cites.

- `Layout(boxes)`: where each word is. Two words share a row when their middles are no further apart, across the
  direction their text runs in, than half the taller one: a page scanned at an angle still reads by row, and print up
  the margin neither tilts the page nor shares a row with it.
- `check_result(...)`: whether there is a doubt for the expert, and which fields to leave out.

Nothing is put right by guessing: a doubtful result is kept and marked for the expert to check. A word with no place
on the picture (a page typed out by the expert) has no row, so there the name must stand right before the cited words
and the unit right after or in them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.ai import provenance
from app.core.focus_rules import ResultFields

OTHER_ROW = "other_row"  # the name, the figure and the unit are not printed together
NO_VALUE = "no_value"  # a name and nothing else
_SAME_ROW = 0.5  # of the taller word's height: far less than the space between two lines, more than a raised letter


@dataclass(frozen=True)
class _Place:
    turn: int  # which way the text runs, in quarter turns: print up the margin is not on a row of the page
    along: float  # position in the direction the words run
    across: float  # position from one line to the next
    height: float


def _middle_angle(angles: list[tuple[float, float]]) -> float:
    """The angle half the text (by length) lies on either side of; one odd word does not move it."""
    angles.sort()
    half, passed = sum(length for _, length in angles) / 2, 0.0
    for angle, length in angles:
        passed += length
        if passed >= half:
            return angle
    return 0.0


class Layout:
    """Where the page's words are, from their boxes (`x1,y1,...,x4,y4`, from the start of the word's top edge)."""

    def __init__(self, boxes: Iterable[tuple[str, Sequence[float]]]) -> None:
        usable = {w: list(b) for w, b in boxes if len(b) == 8 and math.hypot(b[6] - b[0], b[7] - b[1]) > 0}
        turns: dict[int, list[tuple[float, float]]] = {}
        turn_of: dict[str, int] = {}
        for word_id, b in usable.items():
            angle = math.atan2(b[3] - b[1], b[2] - b[0])
            turn = round(angle / (math.pi / 2))
            turn_of[word_id] = turn % 4
            turns.setdefault(turn % 4, []).append((angle - turn * math.pi / 2, math.hypot(b[2] - b[0], b[3] - b[1])))
        slope = {turn: _middle_angle(angles) + turn * math.pi / 2 for turn, angles in turns.items()}
        self._places: dict[str, _Place] = {}
        for word_id, b in usable.items():
            turn = turn_of[word_id]
            ux, uy = math.cos(slope[turn]), math.sin(slope[turn])
            x, y = sum(b[0::2]) / 4, sum(b[1::2]) / 4
            self._places[word_id] = _Place(
                turn, along=x * ux + y * uy, across=y * ux - x * uy, height=math.hypot(b[6] - b[0], b[7] - b[1])
            )

    def together(self, a: str, b: str) -> bool:
        one, two = self._places.get(a), self._places.get(b)
        if one is None or two is None:
            return a == b
        return one.turn == two.turn and abs(one.across - two.across) <= _SAME_ROW * max(one.height, two.height)

    def row(self, word_id: str, live: Iterable[str]) -> list[str]:
        """The live words on `word_id`'s row, in the order they are printed along it."""
        return sorted((w for w in live if self.together(word_id, w)), key=self._along)

    def row_below(self, word_id: str, live: Iterable[str]) -> list[str]:
        """The next row of live words under `word_id`'s, or none."""
        own = self._places.get(word_id)
        under = [
            w
            for w in live
            if own is not None
            and (place := self._places.get(w)) is not None
            and place.turn == own.turn
            and place.across > own.across
            and not self.together(word_id, w)
        ]
        return self.row(min(under, key=lambda w: self._places[w].across), under) if under else []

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


def _without(ids: list[str], words: Mapping[str, str], what: str) -> list[str]:
    """`ids` without the first run of words that says `what`."""
    wanted = provenance.atoms(what)
    for size in range(1, len(ids) + 1) if wanted else ():
        for i in range(len(ids) - size + 1):
            if provenance.atoms(" ".join(words[w] for w in ids[i : i + size])) == wanted:
                return ids[:i] + ids[i + size :]
    return ids


# "mmol/L", "%", "10^9/L", "x10*9/L": the shape of a unit, with no figure of its own
_UNIT_SHAPE = re.compile(r"^\W*(?:[^\d]*[/%][^\d]*|x?10\s*[\^*]\s*\d+\S*)$", re.IGNORECASE)
# A figure as printed: "8", "<0.1", "45%", "4.1mmol/L", "7.9H". Not a code ("R19-332223", "2100871"), a year, a number
# in a list ("3.") or one end of a range in brackets.
_FIGURE = re.compile(r"^[<>≤≥+-]?=?(?!(?:19|20)\d\d$)\d{1,6}(?:[.,]\d+)?(?:%|[^\W\d]\S*)?$")
_RANGE = re.compile(
    r"[(\[][^)\]]*[)\]]|[<>≤≥]=?\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:-|\u2013|\u2014)\s*\d+(?:[.,]\d+)?"
)


def _run_of(ids: list[str], words: Mapping[str, str], what: str) -> list[list[str]]:
    """The shortest run of `ids` that says `what`, from each word it can start at."""
    wanted = provenance.atoms(what)
    runs = []
    for i in range(len(ids)) if wanted else ():
        for j in range(i + 1, len(ids) + 1):
            said = provenance.atoms(" ".join(words[w] for w in ids[i:j]))
            if said == wanted:
                runs.append(ids[i:j])
            if len(said) >= len(wanted):
                break
    return runs


def _before(row: list[str], cited: Collection[str]) -> list[str]:
    """The words of `row` in front of its first cited word."""
    return row[: next((n for n, w in enumerate(row) if w in cited), 0)]


def _digits(atoms: Iterable[str]) -> list[str]:
    return [atom for atom in atoms if any(c.isdigit() for c in atom)]


def _only_notes(row: list[str], words: Mapping[str, str], notes: Iterable[str]) -> bool:
    """Whether a row holds only a range and flags for the figure above it: with these and any range taken out, no
    figure is left, and it does not open with a word of its own, as the next result does with its name."""
    if not row:
        return False
    said = {atom for note in notes for atom in provenance.atoms(note)}
    opens = provenance.atoms(words[row[0]])
    if any(atom.isalpha() and atom not in said for atom in opens):
        return False
    return not any(c.isdigit() for c in _RANGE.sub(" ", " ".join(words[w] for w in row)))


def check_result(
    result: ResultFields,
    fields: Mapping[str, Any],
    value: str,
    word_ids: Sequence[str],
    words: Mapping[str, str],
    layout: Layout,
    date_words: Collection[str] = (),
) -> Checked:
    """What is wrong with a result, if anything. `words` are the page's words that are not crossed out, in reading
    order; the fact has already passed the provenance check, so `value` is in the words it cites.

    `date_words` are the words that print a date: never a figure.

    A result with a figure has all its cited words, its name, its figure and its unit on one row. A finding in words
    ("Normal") may run over several lines: its name is on the row the value stands on, and no line of it has
    words of its own in front, as the next row of a table does. Without a name nothing can be
    compared, so the expert checks it. A name or unit found on another row that has a figure of its own is left out;
    otherwise (a name over two lines, a unit in the heading) it is kept with the mark. A normal range or a flag
    belongs to the figure on its row, or on the row right above when its own row holds nothing else. Any other is left
    out, and the expert checks the result: a wrong range could hide an abnormal figure, and a
    lost one must not go unseen."""
    on_fact = set(word_ids)
    cited = [w for w in words if w in on_fact]
    name, figure, unit = (_said(fields, f) for f in (result.test, result.value, result.unit))

    def text(ids: Iterable[str]) -> list[str]:
        return provenance.atoms(" ".join(words[w] for w in ids))

    def printed(what: str, ids: Iterable[str]) -> bool:
        wanted = provenance.atoms(what)
        return not wanted or provenance.contains_whole(text(ids), wanted)

    # What the cited words say besides the name and the unit. A word shaped like a unit is no finding.
    finding = _without(_without(cited, words, name), words, unit)
    finding = [w for w in finding if text([w]) and not _UNIT_SHAPE.match(words[w])]
    stated = provenance.atoms(figure) or text(finding)
    if not stated:
        return Checked(NO_VALUE)
    numbers = _digits(stated)
    live = list(words)
    first, last = live.index(cited[0]), live.index(cited[-1])
    if not all(layout.placed(w) for w in cited):
        row, whole = live[max(0, first - len(name.split())) : last + 1 + len(unit.split())], True
    elif numbers:
        row = layout.row(next((w for w in finding if set(numbers) & set(text([w]))), cited[0]), words)
        whole = set(cited) <= set(row)
    else:
        starts = [run[0] for run in _run_of(cited, words, figure)] or finding[:1]
        rows = [layout.row(w, words) for w in starts]
        row = next((r for r in rows if printed(name, r)), rows[0] if rows else cited)
        whole = not any(
            w not in on_fact for start in cited if start not in row for w in _before(layout.row(start, words), on_fact)
        )

    def of_another_row(what: str) -> bool:
        """Whether every row that prints `what` has a figure of its own beside it."""
        parts = set(provenance.atoms(what))  # only the rows that hold a word of it: a page has hundreds of words
        rows = [layout.row(w, words) for w in words if layout.placed(w) and parts & set(text([w]))]
        holding = [_without(r, words, what) for r in rows if printed(what, r)]
        return bool(holding) and all(
            any(_FIGURE.match(words[w]) and w not in date_words for w in rest) for rest in holding
        )

    beside = {f: said for f in (result.reference_range, result.flag) if f and (said := _said(fields, f))}
    if numbers and not layout.placed(cited[0]):  # typed out: a range or flag follows the figure
        near = live[first : last + 2 + sum(len(what.split()) for what in (unit, *beside.values()))]
    elif numbers:
        below = layout.row_below(row[0], words)
        near = below if _only_notes(below, words, beside.values()) else []
    else:
        near = row  # a finding in words: nothing is compared
    strays = {f for f, what in beside.items() if numbers and not printed(what, row) and not printed(what, near)}
    apart = [(f, what) for f, what in ((result.test, name), (result.unit, unit)) if f and not printed(what, row)]
    # The figure itself is in the cited words, wherever else on the page it may also be printed.
    leave_out = {result.value} if not printed(figure, cited) else set()
    doubt = OTHER_ROW if apart or leave_out or strays or not whole or not name else None
    if numbers:
        leave_out |= strays | {f for f, what in apart if of_another_row(what)}
    return Checked(doubt, frozenset(leave_out))
