"""A fact's event_date from printed words (architecture 6.4, F12), at ingest and in the repair job.

The model only points at a date. The date is stored when it is found printed in the words the fact cites or, given
the lines of the page, printed above the fact: those words are then kept with the fact as the date's own citation
(`facts.date_word_ids`). A pointer that is printed in neither place, or that disagrees with the date printed in or
beside the fact, gives no date and `please_check`. The model's own writing of a date is never turned into one.
Without a pointer, a single unambiguous date in the cited words is used, then the line above.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.packs import MergedPack
from app.features.pipeline import dates


@dataclass(frozen=True)
class Dated:
    when: dt.date | None = None
    basis: str | None = None
    cite: tuple[str, ...] = ()  # words to add to what the fact cites (the line above)
    date_word_ids: tuple[str, ...] = ()  # the words that print the date


def _hits(pointed: str, found: Sequence[dates.Printed], pack: MergedPack) -> list[dates.Printed]:
    """The dates in `found` that `pointed` writes. A whole date matches a whole date only (the century of a two-digit
    year is the code's to read, never the model's); a two-digit year matches its last two digits."""
    whole = dates.pointer(pointed, pack)
    if whole is not None:
        full = [d for d in found if not d.ambiguous]
        return [d for d in full if d.value == whole] or [d for d in full if d.other == whole]
    short = dates.find([(str(n), t) for n, t in enumerate(pointed.split())], pack)
    if len(short) != 1:
        return []
    want = short[0].value
    return [
        d for d in found if (d.value.day, d.value.month, d.value.year % 100) == (want.day, want.month, want.year % 100)
    ]


def _opens_line(at: int, live: Sequence[tuple[str, str]], lines: Mapping[str, int]) -> bool:
    """Whether the date starting at `at` opens its line, bare or after one short word ("Date:", a weekday)."""
    line = lines.get(live[at][0])
    before = [text for word_id, text in live[max(0, at - 2) : at] if lines.get(word_id) == line]
    return len(before) < 2 and not any(c.isdigit() for text in before for c in text)  # a second date opens nothing


def _ends_line(at: int, live: Sequence[tuple[str, str]], lines: Mapping[str, int]) -> bool:
    return at + 1 == len(live) or lines.get(live[at + 1][0]) != lines.get(live[at][0])


def _pointed(
    pointed: str,
    word_ids: Collection[str],
    live: Sequence[tuple[str, str]],
    lines: Mapping[str, int] | None,
    pack: MergedPack,
    births: Collection[dt.date],
) -> dates.Printed | None:
    """The printed date the model points at, when it stands in the cited words or (with `lines`) on the fact's line
    or above it. A birth date dates nothing.

    A date printed in the cited words, or else on their line, is the fact's own: a pointer that disagrees is refused.
    So is one that skips over the nearest dated line above, as on a card with a line a visit. A dated line is one that
    opens with a date, bare or after one short word; lines right above it that end with a date too (requested,
    collected, reported) are one heading with it."""
    position = {w: i for i, (w, _) in enumerate(live)}
    cited = [position[w] for w in word_ids if w in position]
    printed = [d for d in dates.find(live, pack) if not dates.is_birth(d, births)]
    own = [d for d in printed if set(d.word_ids) <= set(word_ids)]
    if own or lines is None or live[min(cited)][0] not in lines:
        hits = _hits(pointed, own, pack)
        return hits[0] if len({(d.value, d.ambiguous) for d in hits}) == 1 else None
    here = {lines[live[i][0]] for i in cited if live[i][0] in lines}
    beside = [d for d in printed if lines.get(d.word_ids[0]) in here]
    if beside:
        hits = _hits(pointed, beside, pack)
        return hits[0] if hits else None
    above = [d for d in printed if position[d.word_ids[-1]] < min(cited)]
    opens = [n for n, d in enumerate(above) if _opens_line(position[d.word_ids[0]], live, lines)]
    if opens:
        first = opens[-1]
        while first > 0 and all(
            _ends_line(position[d.word_ids[-1]], live, lines) for d in above[first - 1 : first + 1]
        ):
            if lines[above[first].word_ids[0]] - lines[above[first - 1].word_ids[0]] > 1:
                break
            first -= 1
        above = above[first:]
    hits = _hits(pointed, above, pack)
    return hits[-1] if hits else None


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
) -> tuple[dt.date | None, str | None]:
    """The contract's form (slice B, when a fact is checked): only the words the fact cites are looked at."""
    got = _resolve(
        kind, fields, word_ids, ordered, struck, None, pack, allow_century=allow_century, anchor=anchor, births=()
    )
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
    cited = [(w, t) for w, t in live if w in ids]
    if not cited:
        return Dated()
    field = dates.date_field(pack, kind)
    pointed = str((fields.get(field) if field else None) or "").strip()
    if pointed:
        printed = _pointed(pointed, ids, live, lines, pack, births)
    else:
        found = dates.find(cited, pack)
        printed = found[0] if len(found) == 1 else None
    if printed is not None and printed.ambiguous and allow_century:
        printed = dates.resolve_century(printed, anchor or dt.date.today())
    if printed is None or printed.ambiguous:
        return Dated()
    return Dated(printed.value, dates.PRINTED_CENTURY if printed.century else dates.PRINTED, (), printed.word_ids)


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
    nearest: tuple[int, dates.Printed] | None = None
    for printed in dates.find(live, pack):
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
