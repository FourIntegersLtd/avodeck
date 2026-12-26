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

import logging
import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.ai import provenance
from app.core.focus_rules import ResultFields

log = logging.getLogger(__name__)

OTHER_ROW = "other_row"  # the name, the figure and the unit are not printed together
NO_VALUE = "no_value"  # a name and nothing else
NOT_CHECKED = "not_checked"  # the check itself failed
_SAME_ROW = 0.5  # of the taller word's height: far less than the space between two lines, more than a raised letter
_LINE_BELOW = 3.0  # word heights: a line right below, with generous spacing, but not a mark further down the page
_NEARER = 0.8  # of the other distance: less than this is plainly nearer, anything else about as near

_WORD_SPACE = 1.0  # word heights: more between two words of a row is a gap between columns


@dataclass(frozen=True)
class _Place:
    turn: int  # which way the text runs, in quarter turns: print up the margin is not on a row of the page
    along: float  # position in the direction the words run
    across: float  # position from one line to the next
    height: float
    length: float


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
                turn,
                along=x * ux + y * uy,
                across=y * ux - x * uy,
                height=math.hypot(b[6] - b[0], b[7] - b[1]),
                length=math.hypot(b[2] - b[0], b[3] - b[1]),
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

    def touching(self, a: str, b: str) -> bool:
        """Whether two words of a row are a word space apart, not in two columns. Without places, always."""
        one, two = self._places.get(a), self._places.get(b)
        if one is None or two is None:
            return True
        gap = abs(one.along - two.along) - (one.length + two.length) / 2
        return gap <= _WORD_SPACE * max(one.height, two.height)

    def placed(self, word_id: str) -> bool:
        return word_id in self._places


@dataclass(frozen=True)
class Checked:
    doubt: str | None = None  # why the expert must check it: `OTHER_ROW` or `NO_VALUE`
    leave_out: frozenset[str] = frozenset()  # the fields not printed with the figure: never stored


def _said(fields: Mapping[str, Any], name: str | None) -> str:
    value = fields.get(name) if name else None
    return value.strip() if isinstance(value, str) else ""


def _run_of(ids: list[str], words: Mapping[str, str], what: str) -> list[list[str]]:
    """The shortest run of `ids` that says `what`, from each word it can start at. A start is given up at the first
    word that differs, so a page of any length takes one short look per word."""
    wanted = provenance.atoms(what)
    runs = []
    for i in range(len(ids)) if wanted else ():
        said: list[str] = []
        for j in range(i + 1, min(len(ids), i + 2 * len(wanted) + 4) + 1):
            said = provenance.atoms(" ".join(words[w] for w in ids[i:j]))
            if said == wanted:
                runs.append(ids[i:j])
                break
            if len(said) > len(wanted) or said[:-1] != wanted[: max(0, len(said) - 1)]:
                break
    return runs


def _without(ids: list[str], words: Mapping[str, str], what: str) -> list[str]:
    """`ids` without the first of the shortest runs of words that say `what`."""
    runs = _run_of(ids, words, what)
    if not runs:
        return ids
    out = min(runs, key=len)
    return [w for w in ids if w not in out]


def _without_any(ids: list[str], words: Mapping[str, str], what: str) -> list[str]:
    """`ids` without every run of words that says `what`."""
    out = {w for run in _run_of(ids, words, what) for w in run}
    return [w for w in ids if w not in out]


# "mmol/L", "%", "10^9/L", "x10*9/L": the shape of a unit, with no figure of its own
_UNIT_SHAPE = re.compile(r"^\W*(?:[^\d]*[/%][^\d]*|x?10\s*[\^*]\s*\d+\S*)$", re.IGNORECASE)
# A figure as printed: "8", "<0.1", "45%", "4.1mmol/L", "7.9H". Not a code ("R19-332223", "2100871"), a year, a number
# in a list ("3.") or one end of a range in brackets.
_FIGURE = re.compile(r"^[<>≤≥+-]?=?(?!(?:19|20)\d\d$)\d{1,6}(?:[.,]\d+)?(?:%|[^\W\d]\S*)?$")
_LIMITS = r"[<>≤≥]=?\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:-|\u2013|\u2014)\s*\d+(?:[.,]\d+)?"
_RANGE = re.compile(_LIMITS)
_THREE_JOINED = re.compile(r"\d+(?:[.,]\d+)*(?:\s*[-\u2013\u2014]\s*\d+(?:[.,]\d+)*){2}")
_LIMIT = re.compile(r"[^\w<>≤≥]*[<>≤≥]")
_SIGN = re.compile(r"^[^\w<>≤≥]*[<>≤≥]=?$")
_LIMIT_AHEAD = re.compile(r"[<>≤≥][^\w<>≤≥]*\d+(?:[.,]\d+)?[^\w<>≤≥]*$")
# Another result's figure, however it is printed ("(7.9)", "120/80", "1,250,000"), but not a time or a long code.
_OTHER_FIGURE = re.compile(r"^\W*(?!\d{1,2}:\d\d|\d{7,}\W*$)\d")
_NAME_AND_FIGURE = re.compile(r"^[^\W\d].*[:=]\W*\d")  # in one word: "Chol:7.9"
_ENDS = ":"  # after this another name starts ("Lipids: cholesterol")
_CLOSED = tuple(",;)]")  # a flag or range that ends in one of these belongs to what is before it
_UNIT_LETTERS = 2  # a flag this short may be a unit when none was picked out


def _before(row: list[str], cited: Collection[str]) -> list[str]:
    """The words of `row` in front of its first cited word."""
    return row[: next((n for n, w in enumerate(row) if w in cited), 0)]


def _two_ends(ids: list[str], words: Mapping[str, str]) -> list[str]:
    """The words of a range with two ends that starts `ids` ("3.5-5.3", "3.5 - 5.3"), or none."""
    for size in range(1, len(ids) + 1):
        said = " ".join(words[w] for w in ids[:size]).strip(" ,;()[]")
        if said[:1].isdigit() and _RANGE.fullmatch(said):
            return ids[:size]
    return []


def _number(word: str) -> float | None:
    """The number a word prints, or None: with commas between thousands ("1,000"), or a decimal point or comma. What
    starts with a nought has no thousands: "0,125" is a decimal."""
    if found := re.search(r"(?<!\d)[1-9]\d{0,2}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:[.,]\d+)?", word):
        said = found.group()
        thousands = re.match(r"[1-9]\d{0,2}(?:,\d{3})+(?!\d)", said)
        return float(said.replace(",", "" if thousands else "."))
    return None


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
    at: int, live: list[str], words: Mapping[str, str], given: Mapping[str, str], units: Collection[tuple[str, ...]]
) -> tuple[int, int]:
    """Where the words after a typed-out figure stop being surely its own, and where they stop being a unit, a range
    in figures or one of `given` (its "unit", "range" and "flag"). With no unit given, one of `units` may come first.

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
            if not kind and at == start and not given["unit"] and atoms in units:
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


def check_or_mark(
    result: ResultFields,
    fields: Mapping[str, Any],
    value: str,
    word_ids: Sequence[str],
    words: Mapping[str, str],
    layout: Layout,
    date_words: Collection[str],
    units: Collection[str],
    flags: Collection[str],
) -> Checked:
    """`check_result`, which may never cost a fact: when it fails, the result is kept for the expert to check, without
    its unit, range and flag, and the page's other facts are not touched. The log says what kind of fact and error."""
    try:
        return check_result(result, fields, value, word_ids, words, layout, date_words, units, flags)
    except Exception as error:
        log.warning("a result could not be checked: kind=%s error=%s", result.fact_kind, type(error).__name__)
        return Checked(
            NOT_CHECKED, frozenset(f for f in (result.unit, result.reference_range, result.flag) if f and f in fields)
        )


def check_result(
    result: ResultFields,
    fields: Mapping[str, Any],
    value: str,
    word_ids: Sequence[str],
    words: Mapping[str, str],
    layout: Layout,
    date_words: Collection[str] = (),
    units: Iterable[str] = (),
    flags: Iterable[str] = (),
) -> Checked:
    """What is wrong with a result, if anything. `words` are the page's words that are not crossed out, in reading
    order; the fact has already passed the provenance check, so `value` is in the words it cites.

    `date_words` are the words that print a date: never a figure. `units` and `flags` are those the read gave for any
    result of the page: they tell a unit or a flag from the start of a name ("72 kg BMI 24.5").

    A result with a figure has all its cited words, its name, its figure and its unit on one row. A finding in words
    ("Normal") may run over several lines: its name is on the row the value stands on, and no line of it has
    words of its own in front, as the next row of a table does. Without a name nothing can be
    compared, so the expert checks it. A name or unit found on another row that has a figure of its own is left out;
    otherwise (a name over two lines, a unit in the heading) it is kept with the mark. A normal range or a flag
    belongs to the figure on its row, or on the row right above when its own row holds nothing else; a flag must be a
    mark of its own, not part of the name or unit. Any other is left out, and the expert checks the result: a wrong
    range could hide an abnormal figure, and a lost one must not go unseen."""
    on_fact = set(word_ids)
    known_units = {tuple(provenance.atoms(u)) for u in units if u}
    known_flags = {tuple(provenance.atoms(f)) for f in flags if f}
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
    typed = not all(layout.placed(w) for w in cited)  # no place on the picture: only the order of the words counts
    numbers = _digits(stated)
    place = {w: n for n, w in enumerate(live)}
    # The word the value starts at, and the last one it can run to: after the name, when that is cited too.
    named = [w for run in _run_of(cited, words, name)[:1] for w in run]
    values = [w for w in finding if not named or place[w] > place[named[-1]]] or finding or cited
    if numbers:
        starts_at = next((w for w in [*values, *finding] if set(numbers) & set(text([w]))), values[0])
        ends_at, said_in = starts_at, [starts_at]
    else:
        said_in = next(iter(_run_of(values, words, figure)), values)
        starts_at, ends_at = said_in[0], said_in[-1]
    named_by = len(name.split())
    given = {
        "range": beside.get(result.reference_range or "", ""),
        "flag": beside.get(result.flag or "", ""),
        "unit": unit,
    }
    if typed:
        # A range or flag follows the figure, or stands between it and the name: one in front is the result before's.
        begins = place[named[0] if named else starts_at]
        sure, reach = _notes_after(place[ends_at] + 1, live, words, given, known_units)
        own = live[begins:sure]
    else:
        own, reach = layout.row(cited[0], words), 0
    row = own

    def beside_a_limit(ids: list[str], starts: int, ends: int) -> bool:
        """Whether a limit with one end ("<5") stands next to a flag, whatever marks or unit are in between."""
        if ids[starts] in row and ids[ends - 1] in row:  # what stands beyond this result's own words counts too
            starts, ends, ids = row.index(ids[starts]), row.index(ids[ends - 1]) + 1, row
        units = {w for run in _run_of(ids[max(0, starts - 8) : ends + 8], words, unit) for w in run}
        ahead = " ".join(words[w] for w in ids[max(0, starts - 8) : starts] if w not in units and w not in said_in)
        behind = " ".join(words[w] for w in ids[ends : ends + 8] if w not in units)
        return bool(_LIMIT_AHEAD.search(ahead) or _LIMIT.match(behind))

    def marked(ids: list[str]) -> bool:
        """Whether `ids` print the flag as a mark of its own: whole words, or letters straight after the figure
        ("7.9H"), that are not in the name or the unit. In front of the figure it must follow the name, with
        nothing between but the unit, the range or a date: "High sensitivity troponin 3" has no flag.

        Not told apart, so not taken: a flag beside a limit, which may say what the limit is ("High >5.3"), and one or
        two letters after a figure with no unit, which may be its unit ("3 L")."""
        what = given["flag"]
        flag = provenance.atoms(what)
        if not flag:
            return True
        order = {w: n for n, w in enumerate(ids)}
        at = order.get(starts_at, 0)
        may_be_unit = bool(numbers) and not unit and sum(map(len, flag)) <= _UNIT_LETTERS
        letters = provenance.atoms(re.sub(r"^[^a-z]+", "", words[starts_at].casefold()))
        if starts_at in order and numbers and letters == flag != provenance.atoms(unit):
            return not may_be_unit
        rest = _without_any(_without_any(ids, words, name), words, unit)
        others = set(_without_any(rest, words, given["range"])) - set(date_words)
        name_ends = min((order[said[-1]] for said in _run_of(ids, words, name)), default=len(ids))
        # In front of the figure: the words from the name on, with letters, that are not the unit, range or a date.
        lettered = [w for w in ids[name_ends + 1 : at] if w in others and any(c.isalpha() for c in words[w])]
        for run in _run_of(rest, words, what):
            starts, ends = order[run[0]], order[run[-1]] + 1
            before = words[ids[starts - 1]] if starts else ""
            after = words[ids[ends]] if ends < len(ids) else ""
            said = " ".join(words[w] for w in run)
            if (
                before.endswith("/")
                or said.startswith("/")
                or (said.count("(") > said.count(")") and after[:1].isalpha())
            ):
                continue  # the end of a unit ("mmol / L"), or the start of a remark ("(High sensitivity)")
            if may_be_unit or runs_on(run):
                continue
            if starts < at:
                if starts > name_ends and len(lettered) <= len(run) and set(lettered) <= set(run):
                    return True
            elif not beside_a_limit(ids, starts, ends):
                return True
        return False

    def runs_on(run: list[str]) -> bool:
        """Whether a flag word goes straight on into another word, and so may start a name: "High sensitivity CRP",
        "High - sensitivity CRP". One in brackets does not."""
        if not stated or run[-1] not in row or words[run[-1]].rstrip(",;.:")[-1:] in (")", "]"):
            return False
        n = row.index(run[-1]) + 1
        while n < len(row) and is_mark(row[n]) and layout.touching(row[n - 1], row[n]):
            n += 1
        return n < len(row) and is_word(row, n) and layout.touching(row[n - 1], row[n])

    def is_mark(w: str) -> bool:
        """Whether the word is a mark on its own, as in an empty cell ("-", "*"): it is nobody's."""
        return not any(c.isalnum() for c in words[w])

    def beside_it(field: str, ids: list[str]) -> bool:
        return marked(ids) if field == result.flag else printed(beside[field], ids)

    if not stated:
        return Checked(NO_VALUE, frozenset(f for f in beside if not beside_it(f, own)))
    if typed:
        # From the name to the unit right after the figure: a citation may run on into the result before or after.
        starts_row = place[named[0]] if named and place[named[0]] < place[starts_at] else place[starts_at] - named_by
        row, whole = live[max(0, starts_row) : max(place[ends_at] + 1, reach)], True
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

    def names_apart(line: list[str], its_name: list[str]) -> bool:
        """Whether two or more names, in columns, stand before two or more figures ("TSH | CRP | 2.6 | 4.8")."""
        ends = order[its_name[-1]] + 1
        starts = max((n for n in others if n < order[its_name[0]]), default=-1) + 1
        figures = [n for n in range(ends, len(line)) if n in others or line[n] in on_value]
        run = 0
        for n, following in zip(figures, [*figures[1:], len(line)], strict=True):
            run += 1
            if any(is_word(line, k) for k in range(n + 1, following)):
                break
        names, before = 0, None
        for n in range(starts, figures[0] if figures else ends):
            if is_word(line, n) or line[n] in its_name:
                names += before is None or not layout.touching(before, line[n])
                before = line[n]
        return names > 1 and run > 1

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

    # Where this result stands on its row: from its name (or its figure) to the next result's name.
    at = row.index(starts_at) if starts_at in row else 0
    order = {w: n for n, w in enumerate(row)}
    on_value = set(said_in)
    last = max((order[w] for w in on_value if w in order), default=at)
    ranges = _run_of(row, words, given["range"])  # one of them is this result's: the next after the figure
    its_range = next((run for run in ranges if order[run[0]] > last), ranges[-1] if ranges else [])

    def in_words_between(line: list[str], n: int) -> bool:
        """Whether the word at `n` joins two figures in small letters, as in "80 to 100"."""
        if not 0 < n < len(line) - 1 or not words[line[n]].isalpha() or not words[line[n]].islower():
            return False
        beside = (line[n - 1], line[n + 1])
        return all(words[w][:1].isdigit() and layout.touching(line[n], w) for w in beside)

    def range_at(n: int) -> list[str]:
        """The words of a range with two ends that starts at `n`. A dash on its own may be an empty cell: then the
        ends do not rise ("170 - 128"), stand in two columns, or one of them is an end of another range
        ("128 - 130 - 170", "128 - 130 to 170")."""
        said = _two_ends(row[n : n + 3], words)
        if in_chain & set(said):  # "0 - 5 - 45"
            return []
        if len(said) < 3:
            return said
        if in_words_between(row, n - 1):  # "0 to 5 - 45"
            return []
        if not joined(said) or in_words_between(row, n + 3):
            return []
        return said

    def joined(said: list[str]) -> bool:
        """Whether two numbers that rise stand on either side of a dash, a word space apart."""
        low, high = _number(words[said[0]]), _number(words[said[2]])
        if low is None or high is None or low >= high:
            return False
        return all(layout.touching(a, b) for a, b in zip(said, said[1:], strict=False))

    def chained(n: int) -> list[str]:
        """The words of three numbers joined by dashes that start at `n` ("130 - 170 - 180", "130- 170 - 180"), or none:
        a dash may be an empty cell, and nothing shows which two are the range. A range in one word does."""
        for size in range(2, 6):
            run = row[n : n + size]
            if len(run) < size or not layout.touching(run[-2], run[-1]) or run[-1] in date_words:
                return []
            if _THREE_JOINED.fullmatch(" ".join(words[w] for w in run).strip(" ,;()[]")):
                return [] if any(_RANGE.search(words[w]) for w in run) else run
        return []

    in_chain = {w for n in range(len(row)) for w in chained(n)}
    two_ends = {w for n in range(len(row)) for w in range_at(n)}
    notes = {w for what in (unit, given["flag"]) for run in _run_of(row, words, what) for w in run}
    notes |= {*its_range, *two_ends, *date_words}

    def is_figure(w: str) -> bool:
        if w in notes or w in on_value or _UNIT_SHAPE.match(words[w]):  # "10^9/L"
            return False
        return bool(_OTHER_FIGURE.match(words[w]))

    def is_word(line: list[str], n: int) -> bool:
        """Whether the word may be part of a name. One shaped like a unit is a unit only right after a figure, and
        when another figure follows ("INR 1.2 Chol/HDL 4.8") only if it stands a word space from its own."""
        w = line[n]
        if w in notes or not any(c.isalpha() for c in words[w]):
            return False
        after_figure = n > 0 and any(c.isdigit() for c in words[line[n - 1]])
        said = tuple(text([w]))
        if after_figure and said in known_units:
            return False
        if said in known_flags and words[w][-1:] in _CLOSED and any(map(is_figure, line[:n])):
            return False  # "MCV 77 fL (L), Ferritin 9"
        if not after_figure or not _UNIT_SHAPE.match(words[w]):
            return True
        after = line[n + 1] if n + 1 < len(line) else None
        follows = after is not None and (after in on_value or is_figure(after) and not _LIMIT.match(words[after]))
        return follows and (typed or not layout.touching(line[n - 1], w))

    def is_other(w: str) -> bool:
        """Whether the word is, or ends in, the figure of something else."""
        return is_figure(w) or w not in notes and w not in on_value and bool(_NAME_AND_FIGURE.match(words[w]))

    in_front = [said for said in _run_of(row, words, name) if order[said[-1]] < at]
    own_name: list[str] = []
    figures_between: list[int] = []
    if in_front:
        between = row[order[in_front[-1][-1]] + 1 : at + 1]
        figures_between = [n for n, w in enumerate(between[:-1]) if is_other(w)]
        # "TSH 2.6 Cholesterol 4.8": the figure after the name is its own, and the words after that another name.
        if not figures_between or not (
            any(is_word(between, n) for n in range(figures_between[0], len(between) - 1))
            or any(_NAME_AND_FIGURE.match(words[between[n]]) for n in figures_between)
        ):
            own_name = in_front[-1]

    def attached_name() -> bool:
        """Whether the name and the figure are one word ("TSH:2.6")."""
        wanted = provenance.atoms(name)
        held = (text(row[n : n + named_by + 2]) for n in range(at + 1))
        return any(a[: len(wanted)] == wanted and a[len(wanted) :][:1] == numbers[:1] for a in held)

    # A limit may be printed in two words: "< 5".
    signs = {b for a, b in zip(row, row[1:], strict=False) if _SIGN.match(words[a]) and words[b][:1].isdigit()}

    def is_limit(w: str) -> bool:
        return w in signs or bool(_LIMIT.match(words[w]))

    def kind_of(w: str) -> str | None:
        """What a word beside the figures is: a "range", a "flag" or a "unit"."""
        said = tuple(text([w]))
        if w in two_ends or w in its_range or is_limit(w):
            return "range"
        if said and (said == tuple(provenance.atoms(given["flag"])) or said in known_flags):
            return "flag"
        if said and (said == tuple(provenance.atoms(unit)) or said in known_units):
            return "unit"
        return "unit" if _UNIT_SHAPE.match(words[w]) else None

    def figures_of(line: list[str]) -> list[int]:
        """Where the figures of the row are, this result's and others'. A limit with no name in front is a range."""
        figures, worded = [], False
        for n, w in enumerate(line):
            if w in on_value or is_other(w) and (worded or not is_limit(w)):  # a limit alone is a range
                figures.append(n)
                worded = False
            else:
                # A unit or flag that was read is no name, and neither is a word shaped like a unit before any figure.
                noted = tuple(text([w])) in {*known_units, *known_flags} or (not figures and kind_of(w) is not None)
                worded = worded or w in own_name or (is_word(line, n) and not noted)
        return figures

    def settled(held: list[str]) -> list[str]:
        """`held` without the ranges, flags and units at its end that may be those of the next result on the row.

        Where the row has them before its first name, those before the next name are the next result's. Where it has
        them after its last figure, or one is closed off by a comma, or stands beside its figure with a gap after it,
        they are this result's. Otherwise it cannot be told. A unit right after a figure is the figure's, unless
        any of them, or a cell that nothing is known of, comes before the first name."""
        first_kinds, last_kinds, unknown_first = columns
        ending = {run[-1]: run for what in (unit, given["range"], given["flag"]) for run in _run_of(held, words, what)}
        end, dropped = len(held), set()
        while end > 1 and held[end - 1] not in on_value:
            tail = held[end - 1]
            run = ending.get(tail, [tail])
            what = provenance.atoms(" ".join(words[w] for w in run))
            kind = "flag" if given["flag"] and what == provenance.atoms(given["flag"]) else kind_of(tail)
            kind = "unit" if unit and what == provenance.atoms(unit) else kind
            if kind is None and is_mark(tail):
                end -= 1
                continue
            if kind is None:
                break
            end -= len(run)
            beside_it = held[end - 1] if end else tail
            its_unit = kind == "unit" and beside_it in on_value and not unknown_first and first_kinds <= {None}
            follows = row[order[tail] + 1]
            if kind in first_kinds or not (
                its_unit
                or kind in last_kinds
                or words[tail][-1:] in ",;"
                or (layout.touching(beside_it, run[0]) and not layout.touching(tail, follows))
            ):
                dropped |= set(run)
        return [w for w in held if w not in dropped]

    def may_be_result(start: int, columns_first: bool) -> bool:
        """Whether the words from `start` on, with no figure among them, may be another result ("Ferritin | pending").
        After columns that stand before the names any word may start one, else a name and a value do. Those are in two
        columns, where a comment is in one ("Above high limit"); on a row with no columns, any two words may be."""
        named = [n for n in range(start, len(row)) if is_word(row, n) and not kind_of(row[n])]
        gaps = [n for n in range(len(row) - 1) if not layout.touching(row[n], row[n + 1])]
        return bool(named) and (columns_first or (gaps[-1] >= named[0] if gaps else len(named) > 1))

    def columns_of(line: list[str], figures: list[int]) -> tuple[set[str | None], set[str | None], bool]:
        """What the row has before its first name and after its last figure, and whether a cell of its own before the
        first name is none of these."""
        first, final = (figures[0], figures[-1]) if figures else (0, len(line))
        first_name = max((n for n in range(first) if is_word(line, n) or line[n] in own_name), default=0)
        unknown = any(
            is_word(line, n) and not kind_of(line[n]) and not layout.touching(line[n], line[n + 1])
            for n in range(first_name)
        )
        # A row that opens with a figure has a column in front too, whatever it is ("3.5 to 5.3 | K | 4.1").
        unknown |= line[first : first + 1] != [starts_at] and not any(
            line[n] in own_name or (is_word(line, n) and not kind_of(line[n])) for n in range(first)
        )
        # So may one that opens with a word and a range: a unit that was not read ("seconds | <14 | PT").
        unknown |= line[first : first + 1] != [starts_at] and (
            is_limit(line[first]) or in_words_between(line, first + 1)
        )
        # And so does one that opens with an empty cell ("- | INR | 2.4").
        unknown |= bool(line) and is_mark(line[0]) and not kind_of(line[0]) and line[0] not in said_in
        firsts = {kind_of(w) for w in line[:first_name]}
        after = {kind_of(w) for w in line[final + 1 :]}
        if line[final : final + 1] == said_in[-1:]:
            after = set()  # they are this result's: they say nothing of where the others' stand
        elif may_be_result(final + 1, not firsts <= {None}):
            after &= {"unit"} if firsts <= {None} and not unknown and kind_of(line[final + 1]) == "unit" else set()
        return firsts, after, unknown

    figures = figures_of(row)
    columns = columns_of(row, figures) if not typed else (set(), set(), False)
    others = [n for n in figures if row[n] not in on_value]
    shared = own
    crowded = False
    after = [n for n in others if n > last]
    name_next = [n for n in range(last + 1, len(row)) if is_word(row, n) or _NAME_AND_FIGURE.match(words[row[n]])]
    columns_first = not columns[0] <= {None}
    in_words = not after and may_be_result(last + 1, columns_first)
    begins = order[own_name[0]] if own_name else at
    words_before = any(is_word(row, n) and not kind_of(row[n]) for n in range(begins))
    parted = not typed and (bool(others) or in_words or words_before)
    if parted:
        # Other results on the row: this result has what stands between its name and the next name or figure.
        begins = at if figures_between else begins
        stop = min([*after[:1], *(name_next[:1] if after or in_words else []), len(row)])
        own = row[begins:stop]
        if in_words or after and (name_next or columns_first):  # "Low | 60 to 90 | eGFR": a figure may be of a range
            own = settled(own)
        # Columns of one test ("140 138 139 mmol/L 133-146"): figures with nothing between share a unit and a range,
        # printed after the last of them or between the name and the first.
        final = last
        for n in after:
            if any(c.isalpha() or c == "%" for w in row[final + 1 : n] for c in words[w]):
                break
            final = n
        shared = own
        if final > last:
            until = min([n for n in [*others, *name_next] if n > final], default=len(row))
            shared = row[begins:until]
            if until in name_next:
                shared = settled(shared)
        if own_name and figures_between:
            name_ends = order[own_name[-1]] + 1
            column = name_ends + figures_between[0]
            if not any(c.isalpha() or c == "%" for w in row[column + 1 : at] for c in words[w]):
                shared = [*row[name_ends:column], *shared]
        crowded = names_apart(row, own_name) if own_name else False

    def part_of_a_name() -> bool:
        """Whether the page prints more of the name than was given: "cholesterol" of "HDL cholesterol"."""
        front = live[: place[starts_at] + 1] if typed else row[: at + 1]
        if own_name and (n := front.index(own_name[-1]) + 1) < len(front) - 1 and front[n] in two_ends:
            if front[n] not in its_range and layout.touching(front[n - 1], front[n]):
                return True  # "CA 19-9": two numbers of the name, not a range
        if not own_name:  # inside a word: "HDL-cholesterol", but not "TSH:2.6"
            return printed(name, row[: at + 1]) and not attached_name()
        left, right = front.index(own_name[0]) - 1, front.index(own_name[-1]) + 1
        percents = {w for w in front if "%" in words[w] and w not in notes} if "%" not in name else set()
        if {front[n] for n in (left, right) if 0 <= n < len(front) - 1 and (n == right or not left)} & percents:
            return True  # "Neutrophils %" is another test than "Neutrophils"
        while left > 0 and not text([front[left]]) and layout.touching(front[left], front[left + 1]):
            left -= 1
        while right < len(front) - 1 and not text([front[right]]):
            right += 1
        before = left >= 0 and is_word(front, left) and words[front[left]][-1:] not in _ENDS
        after = right < len(front) - 1 and (is_word(front, right) or is_figure(front[right]))
        return (before and layout.touching(front[left], front[left + 1])) or (
            after and layout.touching(front[right - 1], front[right])
        )

    below, after_it = ([], []) if typed else layout.row_below(row[0], words)
    near = below if _only_notes(below, words, [*beside.values(), unit]) and not wants_a_range(after_it) else []
    held = {f: own if f == result.flag else shared for f in beside}
    strays = {f for f in beside if not beside_it(f, held[f]) and not (near and beside_it(f, near))}
    if parted and given["range"] and in_chain:
        strays |= {str(result.reference_range)}  # another result's range may be any two of the three
    apart = [(f, what) for f, what in ((result.test, name), (result.unit, unit)) if f and not printed(what, row)]
    if numbers and name and starts_at in row and printed(name, row) and not printed(name, row[: at + 1]):
        strays |= {str(result.test)}  # printed after the figure: it may be the next result's
    if typed:
        strays |= {f for f, what in apart if printed(what, cited)}  # cited, but not with this figure
    if parted:
        strays |= {str(result.test)} if printed(name, row) and not own_name and name and not attached_name() else set()
        strays |= {str(result.unit)} if unit and printed(unit, row) and not printed(unit, shared) else set()
    # The figure itself is in the cited words, wherever else on the page it may also be printed.
    leave_out = {result.value} if not printed(figure, cited) else set()
    doubt = OTHER_ROW if apart or leave_out or strays or not whole or not name or crowded or part_of_a_name() else None
    leave_out |= strays
    if numbers:
        leave_out |= {f for f, what in apart if of_another_row(what)}
    return Checked(doubt, frozenset(leave_out))
