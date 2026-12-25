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
_LINE_BELOW = 3.0  # word heights: a line right below, with generous spacing, but not a mark further down the page
_NEARER = 0.8  # of the other distance: less than this is plainly nearer, anything else about as near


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

    def row_below(self, word_id: str, live: Iterable[str]) -> tuple[list[str], list[str]]:
        """The row of live words right under `word_id`'s, and the row after that when it is about as near to it. No
        row when it is more than a few lines down, or plainly nearer to the row after it, which it then belongs to."""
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
        if own is None or not under:
            return [], []
        nearest = min(under, key=lambda w: self._places[w].across)
        place = self._places[nearest]
        gap = place.across - own.across
        if gap > _LINE_BELOW * max(own.height, place.height):
            return [], []
        later = [w for w in under if self._places[w].across > place.across and not self.together(nearest, w)]
        if not later:
            return self.row(nearest, under), []
        following = min(later, key=lambda w: self._places[w].across)
        distance = self._places[following].across - place.across
        if distance < _NEARER * gap:
            return [], []
        return self.row(nearest, under), self.row(following, later) if gap >= _NEARER * distance else []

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


def _without_any(ids: list[str], words: Mapping[str, str], what: str) -> list[str]:
    """`ids` without every run of words that says `what`."""
    while len(rest := _without(ids, words, what)) < len(ids):
        ids = rest
    return ids


# "mmol/L", "%", "10^9/L", "x10*9/L": the shape of a unit, with no figure of its own
_UNIT_SHAPE = re.compile(r"^\W*(?:[^\d]*[/%][^\d]*|x?10\s*[\^*]\s*\d+\S*)$", re.IGNORECASE)
# A figure as printed: "8", "<0.1", "45%", "4.1mmol/L", "7.9H". Not a code ("R19-332223", "2100871"), a year, a number
# in a list ("3.") or one end of a range in brackets.
_FIGURE = re.compile(r"^[<>≤≥+-]?=?(?!(?:19|20)\d\d$)\d{1,6}(?:[.,]\d+)?(?:%|[^\W\d]\S*)?$")
_LIMITS = r"[<>≤≥]=?\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:-|\u2013|\u2014)\s*\d+(?:[.,]\d+)?"
_RANGE = re.compile(_LIMITS)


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
    """Whether a row holds nothing but `notes` (this result's range, flag and unit) and a range in figures. Any other
    word means another result may start there, whatever it opens with ("High sensitivity CRP <5")."""
    for note in notes:
        row = _without(row, words, note)
    rest = _RANGE.sub(" ", " ".join(words[w] for w in row))
    return not any(c.isalnum() for c in rest)


def _notes_after(
    at: int, live: list[str], words: Mapping[str, str], given: Mapping[str, str], cited: Collection[str]
) -> tuple[int, int]:
    """Where the words after a typed-out figure stop being surely its own, and where they stop being a unit, a range
    in figures or one of `given` (its "unit", "range" and "flag").

    A typed-out page keeps no lines, so a range or flag right before other words may belong to the result that starts
    there ("3.5-5.3 Potassium 4.1", "High sensitivity CRP"). Those at the end of the page are this result's, and so is
    a flag with a range after it."""
    kinds = {tuple(provenance.atoms(what)): kind for kind, what in given.items() if what}
    start, sure, flagged = at, at, False  # `flagged`: the note before this one is a flag
    while at < len(live):
        for size in range(1, min(6, len(live) - at) + 1):
            said = " ".join(words[w] for w in live[at : at + size])
            atoms = tuple(provenance.atoms(said))
            kind = kinds.get(atoms) if atoms else "unit"
            # A unit that was not picked out: only a cited word, as another may be a name ("Cholesterol/HDL").
            if at == start and size == 1 and not given["unit"] and live[at] in cited and _UNIT_SHAPE.match(said):
                kind = "unit"
            if _RANGE.fullmatch(said.strip(" ,;()[]")):
                kind = "range"
            if kind:
                break
        else:
            return sure, at
        if kind == "range" and flagged:
            sure = at
        flagged = kind == "flag" or flagged and kind == "unit"
        at += size
    return at, at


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
    belongs to the figure on its row, or on the row right above when its own row holds nothing else; a flag must be a
    mark of its own, not part of the name or unit. Any other is left out, and the expert checks the result: a wrong
    range could hide an abnormal figure, and a lost one must not go unseen."""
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
    beside = {f: said for f in (result.reference_range, result.flag) if f and (said := _said(fields, f))}
    live = list(words)
    first, last = live.index(cited[0]), live.index(cited[-1])
    typed = not all(layout.placed(w) for w in cited)  # no place on the picture: only the order of the words counts
    numbers = _digits(stated)
    place = {w: n for n, w in enumerate(live)}
    # The word the value starts at, and the last one it can run to: after the name, when that is cited too.
    named = [w for run in _run_of(cited, words, name)[:1] for w in run]
    values = [w for w in finding if not named or place[w] > place[named[-1]]] or finding or cited
    if numbers:
        starts_at = next((w for w in values if set(numbers) & set(text([w]))), values[0])
        ends_at = starts_at
    else:
        run = next(iter(_run_of(values, words, figure)), values)
        starts_at, ends_at = run[0], run[-1]
    if typed:
        # A range or flag follows the figure, or stands between it and the name: one in front is the result before's.
        begins = place[named[0] if named else starts_at]
        given = {"range": beside.get(result.reference_range or "", ""), "flag": beside.get(result.flag or "", "")}
        sure, reach = _notes_after(place[ends_at] + 1, live, words, {**given, "unit": unit}, on_fact)
        own = live[begins:sure]
    else:
        own, reach = layout.row(cited[0], words), 0

    def marked(ids: list[str]) -> bool:
        """Whether `ids` print the flag as a mark of its own: whole words, or letters straight after the figure
        ("7.9H"), that are not in the name or the unit. In front of the figure it must follow the name, with
        nothing between but the unit, the range or a date: "High sensitivity troponin 3" has no flag."""
        what = beside[result.flag or ""]
        flag = provenance.atoms(what)
        at = ids.index(starts_at) if starts_at in ids else 0
        letters = provenance.atoms(re.sub(r"^[^a-z]+", "", words[starts_at].casefold()))
        if not flag or starts_at in ids and numbers and letters == flag != provenance.atoms(unit):
            return True
        rest = _without_any(_without_any(ids, words, name), words, unit)
        others = _without_any(rest, words, beside.get(result.reference_range or "", ""))
        for run in _run_of(rest, words, what):
            before = words[ids[ids.index(run[0]) - 1]] if ids.index(run[0]) else ""
            ends = ids.index(run[-1]) + 1
            after = words[ids[ends]] if ends < len(ids) else ""
            said = " ".join(words[w] for w in run)
            if (
                before.endswith("/")
                or said.startswith("/")
                or said.count("(") > said.count(")")
                and after[:1].isalpha()
            ):
                continue  # the end of a unit ("mmol / L"), or the start of a remark ("(High sensitivity)")
            if ids.index(run[0]) >= at:
                return True
            ahead = [ids.index(said[-1]) for said in _run_of(ids, words, name)]
            between = (
                [w for w in ids[ahead[0] + 1 : at] if w in others and w not in run and w not in date_words]
                if ahead
                else []
            )
            if ahead and ahead[0] < ids.index(run[0]) and not any(c.isalpha() for w in between for c in words[w]):
                return True
        return False

    def beside_it(field: str, ids: list[str]) -> bool:
        return marked(ids) if field == result.flag else printed(beside[field], ids)

    if not stated:
        return Checked(NO_VALUE, frozenset(f for f in beside if not beside_it(f, own)))
    if typed:
        row, whole = live[max(0, first - len(name.split())) : max(last + 1, reach)], True
    elif numbers:
        row = own = layout.row(starts_at, words)
        whole = set(cited) <= set(row)
    else:
        starts = [run[0] for run in _run_of(cited, words, figure)] or finding[:1]
        rows = [layout.row(w, words) for w in starts]
        row = own = next((r for r in rows if printed(name, r)), rows[0] if rows else cited)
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

    def wants_a_range(own: list[str]) -> bool:
        """Whether a row has a figure and no range, beside it or right under it: the one above it may be its own."""
        figures = [w for w in own if _FIGURE.match(words[w]) and w not in date_words]
        others = [w for w in own if w not in figures[:1]] + (layout.row_below(own[0], words)[0] if own else [])
        return bool(figures) and not _RANGE.search(" ".join(words[w] for w in others))

    below, after_it = ([], []) if typed else layout.row_below(row[0], words)
    near = below if _only_notes(below, words, [*beside.values(), unit]) and not wants_a_range(after_it) else []
    strays = {f for f in beside if not beside_it(f, own) and not (near and beside_it(f, near))}
    apart = [(f, what) for f, what in ((result.test, name), (result.unit, unit)) if f and not printed(what, row)]
    # The figure itself is in the cited words, wherever else on the page it may also be printed.
    leave_out = {result.value} if not printed(figure, cited) else set()
    doubt = OTHER_ROW if apart or leave_out or strays or not whole or not name else None
    leave_out |= strays
    if numbers:
        leave_out |= {f for f, what in apart if of_another_row(what)}
    return Checked(doubt, frozenset(leave_out))
