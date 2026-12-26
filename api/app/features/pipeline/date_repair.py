"""A fact's event_date from printed words (architecture 6.4, F12), at ingest and in the repair job.

The model only points at a date. The date is stored when it is found printed in the words the fact cites or, given
the lines of the page, printed above the fact: those words are then kept with the fact as the date's own citation
(`facts.date_word_ids`). When another dated line stands between them the date is kept and marked `please_check`. A
pointer that is printed in neither place gives no date and `please_check`. The model's own writing of a date is never
turned into one.
Without a pointer, a single unambiguous date in the cited words is used, then the line above.
"""

from __future__ import annotations

import datetime as dt
import itertools
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from app.core.packs import MergedPack
from app.features.pipeline import dates

_BETWEEN = tuple("/.-")  # what stands between the parts of a numeric date


@dataclass(frozen=True)
class Dated:
    when: dt.date | None = None
    basis: str | None = None
    cite: tuple[str, ...] = ()  # words to add to what the fact cites (the line above)
    date_word_ids: tuple[str, ...] = ()  # the words that print the date
    birth_doubt: bool = False  # no date because a birth label may or may not own the one printed there


def _hits(pointed: str, found: Sequence[dates.Printed], pack: MergedPack, *, cited: bool) -> list[dates.Printed]:
    """The dates in `found` that `pointed` writes: the same day, month and year. A year printed with two digits
    matches on those two, and its century is still the code's to read. The model's own form of a date (`2024-04-03`)
    matches such a year only in the cited words."""
    whole = dates.pointer(pointed, pack)
    if whole is not None:
        full = [d for d in found if not d.ambiguous]
        exact = [d for d in full if d.value == whole] or [d for d in full if d.other == whole]
        if exact or (dates.ISO.match(pointed) and not cited):
            return exact
        want = whole
    else:
        short = dates.find([(str(n), t) for n, t in enumerate(pointed.split())], pack)
        if len(short) != 1:
            return []
        want = short[0].value
        if any(not d.ambiguous and _written(d.value) == _written(want) for d in found):
            return [d for d in found if _written(d.value) == _written(want)]
    return [d for d in found if (d.ambiguous or whole is None) and _written(d.value) == _written(want)]


def _written(day: dt.date) -> tuple[int, int, int]:
    return day.day, day.month, day.year % 100


def printed_on(
    live: Sequence[tuple[str, str]], lines: Mapping[str, int] | None, pack: MergedPack
) -> list[dates.Printed]:
    """The dates printed in `live`, with those read as two or three words of one line ("12/05/ 86")."""
    found = dates.find(live, pack)
    used = {w for d in found for w in d.word_ids}
    for i in range(len(live)):
        for size in (3, 2):
            part = live[i : i + size]
            if len(part) < size or used & {w for w, _ in part}:
                continue
            if lines is not None and len({lines.get(w) for w, _ in part}) != 1:
                continue
            texts = [t for _, t in part]
            if any(a[-1:] not in _BETWEEN and b[:1] not in _BETWEEN for a, b in itertools.pairwise(texts)):
                continue
            joined = dates.find([("", "".join(texts))], pack)
            if len(joined) == 1:
                found.append(replace(joined[0], word_ids=tuple(w for w, _ in part)))
                used |= set(found[-1].word_ids)
    place = {w: n for n, (w, _) in enumerate(live)}
    return sorted(found, key=lambda d: place[d.word_ids[0]])


def _opens_line(at: int, live: Sequence[tuple[str, str]], lines: Mapping[str, int], pack: MergedPack) -> bool:
    """Whether the date starting at `at` opens its line: bare, or after a label ("Date:") or the day of the week."""
    line = lines.get(live[at][0])
    before = [text for word_id, text in live[max(0, at - 2) : at] if lines.get(word_id) == line]
    if len(before) < 2 and any(c.isdigit() for text in before for c in text):
        return False  # a second date on the line opens nothing
    return not before or len(before) == 1 and (before[0].endswith(":") or dates.names_a_day(before[0], pack))


def _heading_line(date: dates.Printed, live: Sequence[tuple[str, str]], lines: Mapping[str, int]) -> bool:
    """Whether a date's line reads as part of a heading: it ends with the date, or opens with a label ("Reported:")."""
    place = {w: i for i, (w, _) in enumerate(live)}
    first, last = place[date.word_ids[0]], place[date.word_ids[-1]]
    line = lines.get(live[first][0])
    ends = last + 1 == len(live) or lines.get(live[last + 1][0]) != line
    labelled = first > 0 and lines.get(live[first - 1][0]) == line and live[first - 1][1].endswith(":")
    return ends or labelled


def _pointed(
    pointed: str,
    word_ids: Collection[str],
    live: Sequence[tuple[str, str]],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    births: Collection[dt.date],
) -> tuple[dates.Printed | None, bool]:
    """The printed date the model points at, and whether it is surely the fact's: it stands in the cited words or
    (with `lines`) on their line or above them. A birth date dates nothing.

    It is not sure when a line that opens with another date (bare, after a label or after the day of the week) stands
    between the two, or is the fact's own: on a card with a line a visit that is another visit's date, but the line may
    as well say "Review: 14/06/2021". The page cannot tell, so the date is kept for the expert to check. Dated heading
    lines right above each other (requested, collected, reported) are one heading, and any other date near the fact
    ("previous 01/02/2020") raises no doubt."""
    position = {w: i for i, (w, _) in enumerate(live)}
    cited = [position[w] for w in word_ids if w in position]
    printed = [d for d in printed_on(live, lines, pack) if not dates.is_birth(d, births)]
    hits = _hits(pointed, [d for d in printed if set(d.word_ids) <= set(word_ids)], pack, cited=True)
    if hits:
        return (hits[0] if len({(d.value, d.ambiguous) for d in hits}) == 1 else None), True
    if lines is None or live[min(cited)][0] not in lines:
        return None, False
    here = {lines[live[i][0]] for i in cited if live[i][0] in lines}
    beside = [d for d in printed if lines.get(d.word_ids[0]) in here]
    hits = _hits(pointed, beside, pack, cited=False)
    if hits:
        return hits[0], True
    above = [d for d in printed if position[d.word_ids[-1]] < min(cited) and d not in beside]
    hits = _hits(pointed, above, pack, cited=False)
    if not hits:
        return None, False
    if any(_opens_line(position[d.word_ids[0]], live, lines, pack) for d in beside):
        return hits[-1], False
    opens = [n for n, d in enumerate(above) if _opens_line(position[d.word_ids[0]], live, lines, pack)]
    first = opens[-1] if opens else 0
    while first > 0 and all(_heading_line(d, live, lines) for d in above[first - 1 : first + 1]):
        if lines[above[first].word_ids[0]] - lines[above[first - 1].word_ids[0]] > 1:
            break
        first -= 1
    return hits[-1], hits[-1] in above[first:]


def _doubtful_births(
    live: Sequence[tuple[str, str]],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    anchor: dt.date | None,
    births: Collection[dt.date],
) -> set[str]:
    """The words of dates a birth label may or may not own. The recorded date of birth is never among them: it is the
    birth date wherever it stands. Another date is doubtful when a date of birth is recorded (it is another day), when
    it opens the line after the label, or when an empty bracket or cell stands between them. The label is the last word
    before the date that holds a letter: a dash or bar is not one."""
    labelled, _ = dates.labelled_births(live, pack, anchor)
    if not labelled:
        return set()
    place = {w: i for i, (w, _) in enumerate(live)}
    out: set[str] = set()
    for date in dates.find([(w, t) for w, t in live if w in labelled], pack):
        if births and dates.is_birth(date, births):
            continue
        first = date.word_ids[0]
        at = place[first] - 1
        while at >= 0 and not any(c.isalpha() for c in live[at][1]):
            at -= 1
        between = "".join(t for _, t in live[at + 1 : place[first]])
        empty = any(mark in between for mark in ("()", "[]", "{}", "<>", "||"))
        own_line = lines is None or (at >= 0 and lines.get(live[at][0]) == lines.get(first))
        if empty or not own_line or births:
            out |= set(date.word_ids)
    return out


def _doubt_near(
    word_ids: Sequence[str],
    live: Sequence[tuple[str, str]],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    anchor: dt.date | None,
    births: Collection[dt.date],
) -> bool:
    """Whether a doubtful birth reading is one that could date the fact: in the cited words, on their line or on the
    line above."""
    unsure = _doubtful_births(live, lines, pack, anchor, births)
    if not unsure:
        return False
    near = set(word_ids)
    if lines is not None:
        first = min((lines[w] for w in word_ids if w in lines), default=None)
        near |= {w for w, _ in live if first is not None and lines.get(w) in (first - 1, first)}
    return bool(unsure & near)


def _doubt_between(
    date_words: Collection[str],
    word_ids: Collection[str],
    live: Sequence[tuple[str, str]],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    anchor: dt.date | None,
    births: Collection[dt.date],
) -> bool:
    """Whether a doubtful birth reading stands anywhere between the words of the date chosen and the fact. The date
    is left out of what the date is read from, so nothing else sees that another dated line is in the way."""
    unsure = _doubtful_births(live, lines, pack, anchor, births)
    place = {w: i for i, (w, _) in enumerate(live)}
    span = [place[w] for w in (*date_words, *word_ids) if w in place]
    return bool(span) and any(min(span) <= place[w] <= max(span) for w in unsure)


def _labelled(live: Sequence[tuple[str, str]], pack: MergedPack, anchor: dt.date | None) -> list[dt.date]:
    """The dates the page prints after a birth label."""
    return dates.labelled_births(live, pack, anchor)[1]


def resolve_fact_event_date(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    pack: MergedPack,
    *,
    allow_century: bool = False,
    anchor: dt.date | None = None,
    dates_of_birth: Collection[dt.date] = (),
    boxes: Sequence[tuple[str, Sequence[float]]] | None = None,
) -> tuple[dt.date | None, str | None]:
    """The contract's form (slice B, when a fact is checked): only the words the fact cites are dated from. `boxes`
    (word id and polygon) tell the lines, so a birth label that stands alone is seen as it is at ingest."""
    live = [(w, t) for w, t in ordered if w not in struck]
    lines = None if boxes is None else dates.line_numbers(boxes)
    if _doubt_near(word_ids, live, lines, pack, anchor, dates_of_birth):
        return None, dates.PLEASE_CHECK  # before any date is read: never another one unmarked
    got = _resolve(
        kind, fields, word_ids, ordered, struck, None, pack, allow_century=allow_century, anchor=anchor,
        births=dates_of_birth,
    )  # fmt: skip
    # The same guards as at ingest (`date_a_fact`): nothing from before the birth, nothing silently left out.
    born = min(dates_of_birth, default=None)
    if got.when is not None and (
        (born is not None and got.when < born)
        or got.when in _labelled(live, pack, anchor)
        or _doubt_between(got.date_word_ids, word_ids, live, lines, pack, anchor, dates_of_birth)
    ):
        return None, dates.PLEASE_CHECK
    return got.when, got.basis


def _resolve(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    *,
    allow_century: bool,
    anchor: dt.date | None,
    births: Collection[dt.date],
) -> Dated:
    ids = set(word_ids)
    live = [(w, t) for w, t in ordered if w not in struck]
    # A date printed after a birth label dates nothing, whether or not a date of birth is recorded.
    labelled, _ = dates.labelled_births(live, pack, anchor)
    live = [(w, t) for w, t in live if w not in labelled]
    cited = [(w, t) for w, t in live if w in ids]
    if not cited:
        return Dated()
    field = dates.date_field(pack, kind)
    pointed = str((fields.get(field) if field else None) or "").strip()
    if pointed:
        printed, sure = _pointed(pointed, ids, live, lines, pack, births)
    else:
        found = [d for d in dates.find(cited, pack) if not dates.is_birth(d, births)]  # a birth date dates nothing
        printed, sure = found[0] if len(found) == 1 else None, True
    if printed is not None and printed.ambiguous and allow_century:
        printed = dates.resolve_century(printed, anchor or dt.date.today())
    if printed is None or printed.ambiguous:
        return Dated()
    basis = dates.PLEASE_CHECK if not sure else dates.PRINTED_CENTURY if printed.century else dates.PRINTED
    return Dated(printed.value, basis, (), printed.word_ids)


def line_above_date(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date | None = None,
    skip: Collection[dt.date] = (),
) -> tuple[dt.date | None, str | None, list[str]]:
    """The date printed on the fact's own line, or the line immediately above it (never below).

    For a fact with a date field the model left empty. Returns the date, its basis and the date's
    word IDs, which the caller adds to the fact's citations so provenance covers the date."""
    field = dates.date_field(pack, kind)
    if field is None or str(fields.get(field) or "").strip():
        return None, None, []
    return line_above_of(word_ids, ordered, struck, lines, pack, anchor=anchor, skip=skip)


def line_above_of(
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date | None = None,
    skip: Collection[dt.date] = (),
    blocked: Sequence[tuple[int, int]] = (),
) -> tuple[dt.date | None, str | None, list[str]]:
    """The date printed before the first of `word_ids`, on its own line or the line directly above it
    (never below). A date in `skip` (a known date of birth) is never used, and nor is a date with a word
    inside one of `blocked` (the word-number ranges, from 1, of the page's entries: that date belongs to
    another entry)."""
    live = [(w, t) for w, t in ordered if w not in struck]
    number = {w: n for n, (w, _) in enumerate(ordered, start=1)}
    position = {w: i for i, (w, _) in enumerate(live)}
    first = min((position[w] for w in word_ids if w in position), default=None)
    if first is None or live[first][0] not in lines:
        return None, None, []
    here = lines[live[first][0]]
    anchor = anchor or dt.date.today()
    labelled, _ = dates.labelled_births(live, pack, anchor)
    nearest: tuple[int, dates.Printed] | None = None
    for printed in dates.find(live, pack):
        if set(printed.word_ids) & labelled:
            continue
        last = position[printed.word_ids[-1]]
        if last >= first or lines.get(printed.word_ids[-1]) not in (here, here - 1):
            continue
        if dates.is_birth(printed, skip):
            continue
        if any(a <= number[w] <= b for w in printed.word_ids for a, b in blocked):
            continue
        if nearest is None or last > nearest[0]:
            nearest = (last, printed)
    if nearest is None:
        return None, None, []
    printed = nearest[1]
    when: dt.date | None = printed.value
    if printed.ambiguous:
        text = " ".join(t for w, t in live if w in printed.word_ids)
        when = dates.century_from_ambiguous_text(text, pack, anchor)
        if when is not None and skip and when < min(skip):
            when = None
    if when is None or when in skip:
        return None, None, []
    return when, dates.LINE_ABOVE, list(printed.word_ids)


def borrowed(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
) -> bool:
    """Whether the date among a fact's cited words came from the line above: the model pointed at none, and it is
    printed on an earlier line than the end of the citation (`cited_with` added its words)."""
    field = dates.date_field(pack, kind)
    if field is None or str(fields.get(field) or "").strip():
        return False
    ids = set(word_ids)
    cited = [(w, t) for w, t in ordered if w in ids and w not in struck and w in lines]
    found = dates.find(cited, pack)
    return bool(found) and lines[found[0].word_ids[-1]] < lines[cited[-1][0]]


def cited_with(word_ids: Sequence[str], extra: Sequence[str], ordered: Sequence[tuple[str, str]]) -> list[str]:
    """The run of words from the date's start to the fact's end, in reading order.

    Citations must be one unbroken run (provenance check), so the words between the date and the
    fact are cited too; the fact's own value is still found inside the run."""
    place = {w: i for i, (w, _) in enumerate(ordered)}
    known = [place[w] for w in (*word_ids, *extra) if w in place]
    if not known:
        return list(word_ids)
    return [w for w, _ in ordered[min(known) : max(known) + 1]]


def resolve_dated(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
    line_above: bool = True,
    dates_of_birth: Collection[dt.date] = (),
) -> tuple[dt.date | None, str | None, list[str]]:
    """`date_a_fact` as (date, basis, extra word IDs to cite)."""
    got = date_a_fact(
        kind, fields, word_ids, ordered, struck, lines, pack,
        anchor=anchor, line_above=line_above, dates_of_birth=dates_of_birth,
    )  # fmt: skip
    return got.when, got.basis, list(got.cite)


def date_a_fact(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
    line_above: bool = True,
    dates_of_birth: Collection[dt.date] = (),
) -> Dated:
    """A fact's date at ingest and in the repair job: printed, century-read, or from the line above.

    With no date, basis is `please_check` when the model pointed at a date that is not printed where the fact is,
    or could not be read, else None."""
    live = [(w, t) for w, t in ordered if w not in struck]
    if _doubt_near(word_ids, live, lines, pack, anchor, dates_of_birth):
        # Asked before any date is read: no date and marked, never another date unmarked.
        return Dated(basis=dates.PLEASE_CHECK, birth_doubt=True)
    got = _chosen(
        kind, fields, word_ids, ordered, struck, lines, pack,
        anchor=anchor, line_above=line_above, dates_of_birth=dates_of_birth,
    )  # fmt: skip
    if got.when is not None and (
        got.when in _labelled(live, pack, anchor)  # printed again without its label, it is still a birth date
        or _doubt_between(got.date_word_ids, word_ids, live, lines, pack, anchor, dates_of_birth)
    ):
        return Dated(basis=dates.PLEASE_CHECK, birth_doubt=True)
    return got


def _chosen(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
    line_above: bool,
    dates_of_birth: Collection[dt.date],
) -> Dated:
    got = _resolve(
        kind, fields, word_ids, ordered, struck, lines, pack, allow_century=True, anchor=anchor, births=dates_of_birth
    )
    born = min(dates_of_birth, default=None)
    if got.basis == dates.PRINTED_CENTURY and got.when is not None and born is not None and got.when < born:
        return Dated(basis=dates.PLEASE_CHECK)  # no century fits: never shown as a date before the birth
    if got.when is not None:
        return got
    if line_above:
        when, basis, extra = line_above_date(
            kind, fields, word_ids, ordered, struck, lines, pack, anchor=anchor, skip=dates_of_birth
        )
        if when is not None:
            return Dated(when, basis, tuple(extra), tuple(extra))
    field = dates.date_field(pack, kind)
    if field and str(fields.get(field) or "").strip():
        return Dated(basis=dates.PLEASE_CHECK)
    return Dated()


def still_printed(
    kind: str,
    fields: Mapping[str, Any],
    when: dt.date,
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
    dates_of_birth: Collection[dt.date] = (),
) -> Dated | None:
    """The date `when` as `date_a_fact` finds it printed where the fact is, or None. For the repair job: the pointer
    kept with a fact is dropped when the model wrote the date another way than the page does ("03/02/2024" for
    "3 Feb 2024"), so the date the fact has stands in for it."""
    field = dates.date_field(pack, kind)
    if field is None:
        return None
    day, month = (when.month, when.day) if pack.date_order == "MDY" else (when.day, when.month)
    for pointer in (when.isoformat(), f"{day}/{month}/{when.year % 100:02}"):
        got = date_a_fact(
            kind, {**fields, field: pointer}, word_ids, ordered, struck, lines, pack,
            anchor=anchor, line_above=False, dates_of_birth=dates_of_birth,
        )  # fmt: skip
        if got.when == when:
            return got
    return None


def repaired(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    stored: dt.date | None,
    basis: str | None,
    has_words: bool,
    checked: bool,
    anchor: dt.date,
    dates_of_birth: Collection[dt.date] = (),
) -> Dated | None:
    """What the repair job writes for a fact, or None to leave it as it is. `stored` and `basis` are what it has,
    `has_words` whether the words printing its date are kept with it, `checked` whether the expert has checked it.

    A date is never dropped while it is printed on the page, only marked `please_check`. Another date takes its place
    only when the pointer kept with the fact says so, or it is the same printed day read in the other century. A date
    the software refused is never filled in without a pointer, so a second run gives the same answer."""
    if checked and stored is not None:
        return None  # the expert's own: its date is never changed here
    field = dates.date_field(pack, kind)
    pointed = str((fields.get(field) if field else None) or "").strip()
    if stored is not None:
        live = [(w, t) for w, t in ordered if w not in struck]
        births = [*dates_of_birth, *_labelled(live, pack, anchor)]
        if stored in births:  # a birth date dates nothing: the pointer's other date takes its place, or none does
            read = _resolve(
                kind, fields, word_ids, ordered, struck, lines, pack,
                allow_century=True, anchor=anchor, births=dates_of_birth,
            )  # fmt: skip
            if pointed and read.when is not None and read.when not in births:
                return replace(read, basis=dates.PLEASE_CHECK)
            return Dated(basis=dates.PLEASE_CHECK)
    marked = stored is not None and basis == dates.PLEASE_CHECK
    if stored is not None and marked and dates.doubtful(stored, dates_of_birth, anchor):
        return None  # marked and still impossible
    if stored is None and basis == dates.PLEASE_CHECK and not pointed:
        return None  # refused before: nothing says which date it is
    got = date_a_fact(
        kind, fields, word_ids, ordered, struck, lines, pack,
        anchor=anchor, line_above=not checked, dates_of_birth=dates_of_birth,
    )  # fmt: skip
    if basis == dates.LINE_ABOVE and stored is not None and not got.birth_doubt:
        labelled = dates.labelled_births([(w, t) for w, t in ordered if w not in struck], pack, anchor)[1]
        if stored not in labelled:
            return None  # a date from the line above is read again only when it is, or may be, a birth date
    if got.birth_doubt and pointed and stored is not None and not marked:
        # The kept pointer still says which date is the fact's: a stored date it contradicts is corrected, marked.
        read = _resolve(
            kind, fields, word_ids, ordered, struck, lines, pack,
            allow_century=True, anchor=anchor, births=dates_of_birth,
        )  # fmt: skip
        live = [(w, t) for w, t in ordered if w not in struck]
        if read.when is not None and read.when != stored and read.when not in _labelled(live, pack, anchor):
            return replace(read, basis=dates.PLEASE_CHECK)
    another_century = (
        stored is not None and got.when is not None and got.when != stored and _written(got.when) == _written(stored)
    )
    if (
        another_century
        and basis == dates.PRINTED_CENTURY
        and stored is not None
        and not dates.doubtful(stored, dates_of_birth, anchor)
    ):
        return None  # the century it was given still stands: later records do not move the page on
    if stored is None:
        if got.when is None:
            # As at ingest, a date left out in doubt is marked; a fact already marked or checked is left as it is.
            return got if got.birth_doubt and basis is None and not checked else None
    elif marked and not pointed:
        words = _dated_above(
            stored, word_ids, ordered, struck, lines, pack, anchor=anchor, dates_of_birth=dates_of_birth
        )
        held = still_printed(
            kind, fields, stored, word_ids, ordered, struck, lines, pack,
            anchor=anchor, dates_of_birth=dates_of_birth,
        )  # fmt: skip
        # The same "dated line between" rule that puts a mark on, so the next run does not take it off again.
        if words is None or held is None or held.basis == dates.PLEASE_CHECK:
            return None  # not read again with nothing dated between: the date stays, and so does its mark
        if got.when != stored:
            got = Dated(stored, dates.LINE_ABOVE, (), words)
        elif got.basis in (dates.PRINTED, dates.PRINTED_CENTURY) and borrowed(
            kind, fields, word_ids, ordered, struck, lines, pack
        ):
            got = replace(got, basis=dates.LINE_ABOVE)
    elif marked and got.when != stored:
        return None  # possible now, but the pointer does not give it: the date stays, and so does its mark
    elif marked:
        if got.basis == dates.PLEASE_CHECK and has_words:
            return None
        if got.basis in (dates.PRINTED, dates.PRINTED_CENTURY) and borrowed(
            kind, fields, word_ids, ordered, struck, lines, pack
        ):
            got = replace(got, basis=dates.LINE_ABOVE)
    elif got.when != stored or got.basis == dates.LINE_ABOVE:
        held = still_printed(
            kind, fields, stored, word_ids, ordered, struck, lines, pack,
            anchor=anchor, dates_of_birth=dates_of_birth,
        )  # fmt: skip
        other_century = basis == dates.PRINTED_CENTURY and another_century
        pointed_to = bool(pointed) and got.when is not None and got.basis != dates.LINE_ABOVE
        if held is not None:
            got = held
        elif got.when != stored and not other_century and not pointed_to:
            words = _printed_at_all(stored, ordered, struck, lines, pack, anchor=anchor)
            if words is None:
                got = Dated(basis=dates.PLEASE_CHECK)  # printed nowhere on the page: it was never read from it
            else:
                got = Dated(stored, dates.PLEASE_CHECK, (), words)
    if stored is not None and not marked and got.when == stored and has_words and got.basis != dates.PLEASE_CHECK:
        return None  # the date it has holds
    _, checked_basis = dates.checked(got.when, got.basis, dates_of_birth, anchor)
    if checked and stored is None and checked_basis != dates.PRINTED:
        return None  # the expert has checked the fact and no screen marks it: only a date printed in full is added
    return replace(got, basis=checked_basis)


def _dates_but_births(
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    anchor: dt.date,
) -> list[dates.Printed]:
    """The page's printed dates, without those printed after a birth label."""
    live = [(w, t) for w, t in ordered if w not in struck]
    births, _ = dates.labelled_births(live, pack, anchor)
    return [d for d in printed_on(live, lines, pack) if not set(d.word_ids) & births]


def _prints(date: dates.Printed, day: dt.date) -> bool:
    if date.ambiguous:
        return any(d is not None and _written(d) == _written(day) for d in (date.value, date.other))
    return day in (date.value, date.other)


def _printed_at_all(
    day: dt.date,
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
) -> tuple[str, ...] | None:
    """The words that print `day` anywhere on the page, or None: as a date the software reads, or else as its day,
    month and year side by side in a form it does not. A loose match only ever keeps a date, marked."""
    found = _dates_but_births(ordered, struck, lines, pack, anchor)
    read = next((d.word_ids for d in found if _prints(d, day)), None)
    if read:
        return read
    labelled, _ = dates.labelled_births([(w, t) for w, t in ordered if w not in struck], pack, anchor)
    return _written_loosely(day, ordered, struck | labelled, lines, pack)


_PARTS = re.compile(r"\d+(?:[^\W\d_]{1,3}(?![^\W\d_]))?|[^\W\d_]+")  # "12th" is one part, 12


def _written_loosely(
    day: dt.date, ordered: Sequence[tuple[str, str]], struck: set[str], lines: Mapping[str, int], pack: MergedPack
) -> tuple[str, ...] | None:
    parts: list[tuple[str, str]] = []
    for word_id, text in ordered:
        if word_id not in struck:
            parts += [(word_id, part) for part in _PARTS.findall(text)]

    def number(part: str) -> int | None:
        digits = "".join(itertools.takewhile(str.isdigit, part))
        return int(digits) if digits else None

    def month(part: str) -> int | None:
        if part[0].isdigit():
            return number(part)
        if len(part) < 3:
            return None
        named = dates.read_date(f"1 {part} 2000", pack)
        return named.month if named else None

    for i in range(len(parts) - 2):
        three = parts[i : i + 3]
        if len({lines.get(w) for w, _ in three}) != 1:
            continue
        a, b, c = (part for _, part in three)
        first, second = (b, a) if pack.date_order == "MDY" else (a, b)
        orders = [(first, second), (b, a) if not a[0].isdigit() else (a, b)]  # a month named first
        if number(c) in (day.year, day.year % 100) and any(
            number(d) == day.day and month(m) == day.month for d, m in orders
        ):
            return tuple(dict.fromkeys(w for w, _ in three))
    return None


def _dated_above(
    day: dt.date,
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    pack: MergedPack,
    *,
    anchor: dt.date,
    dates_of_birth: Collection[dt.date] = (),
) -> tuple[str, ...] | None:
    """The words printing `day` on the nearest dated line at or above the fact, when that line prints no other date:
    nothing dated stands between the two."""
    last = max((lines[w] for w in word_ids if w in lines), default=None)
    if last is None:
        return None
    found = [
        d for d in _dates_but_births(ordered, struck, lines, pack, anchor) if not dates.is_birth(d, dates_of_birth)
    ]
    above = [(lines[d.word_ids[-1]], d) for d in found if lines.get(d.word_ids[-1], last + 1) <= last]
    if not above:
        return None
    nearest = max(line for line, _ in above)
    there = [d for line, d in above if line == nearest]
    # Read the pack's way round: a day and month that only match swapped do not take a mark off.
    same = all(d.value == day or d.ambiguous and _written(d.value) == _written(day) for d in there)
    return there[0].word_ids if same else None
