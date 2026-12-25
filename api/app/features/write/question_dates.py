"""The days a question's own wording names (WRONG-014), read by code: no AI, and nothing guessed.

A whole date, a month with its year, and what is joined to one of them as a period ("from March to May 2021",
"2015-2018") count; the answer runs from the first day named to the last. Figures are read in the pack's order only.
A year standing alone does not count: it is as often the name of a document. A date of birth, and a day still to
come, are never days of care.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.ai.pii import DATE_OF_BIRTH
from app.core.dates import read_whole_date
from app.core.packs import MergedPack

Days = tuple[date, date]
"""The first and the last day, both included."""

_JOINING = {"en": ("to", "and", "until", "till", "through")}
"""The words that join two dates into a period, by language. A dash joins them in any language."""

_GAP = r"[\s.,/\-]+"
_DAY = r"(?<![\w.,/])(?P<d>\d{1,2})(?:st|nd|rd|th)?"
_MONTH = r"(?<!\w)(?P<m>[^\W\d_]{3,})"
_YEAR = r"(?P<y>\d{4})(?!\w|[/.]\d)"
_LONE_YEAR = r"(?<![\w./-])(?P<{}>(?:19|20)\d\d)"
_DAY_MONTH = rf"{_DAY}{_GAP}(?:of\s+)?{_MONTH}"
_MONTH_DAY = rf"{_MONTH}{_GAP}(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)"
_FIGURES = re.compile(
    r"(?<![\w./])\d{1,2}(?P<s>[./])\d{1,2}(?P=s)\d{4}(?![\w/]|\.\d)"
    r"|(?<![\w./-])(?:\d{4}(?P<t>[./-])\d{1,2}(?P=t)\d{1,2}|\d{1,2}-\d{1,2}-\d{4})(?![\w/-]|\.\d)"
)
_SHORT_YEAR = re.compile(r"(?<![\w./-])(?P<start>\d{1,2}(?P<s>[/-])\d{1,2}(?P=s))(?P<yy>\d\d)(?![\w/-]|\.\d)")
_WORDED = tuple(re.compile(rf"{shape}{_GAP}{_YEAR}", re.IGNORECASE) for shape in (_DAY_MONTH, _MONTH_DAY, _MONTH))


_DAY_BEFORE = re.compile(rf"{_DAY}\s+(?:of\s+)?$", re.IGNORECASE)
_NEAR = 40
"""How far before a date to look for a shorter form joined to it, in characters."""


@dataclass(frozen=True)
class _Named:
    """One date or month in the text: where it stands and the days it covers."""

    at: int
    to: int
    first: date
    last: date


def days_named(text: str, pack: MergedPack, *, today: date | None = None, births: Collection[date] = ()) -> Days | None:
    """The first and last day `text` names, or None when it names none."""
    now = today or datetime.now(ZoneInfo(pack.timezone)).date()
    for start, end, kind in pack.identifier_recognisers()(text):
        if kind == DATE_OF_BIRTH:
            text = f"{text[:start]}{' ' * (end - start)}{text[end:]}"
    named = [n for n in _standing(text, pack, now) if n.first <= now and not (n.first == n.last and n.first in births)]
    if not named:
        return None
    spans = [_joined(text, pack, named, i) for i in range(len(named))]
    return min(first for first, _ in spans), min(now, max(last for _, last in spans))


def _standing(text: str, pack: MergedPack, now: date) -> list[_Named]:
    """Every date that can be read by itself, in reading order; of two that overlap, the one that starts first."""
    found = sorted(_readable(text, pack, now), key=lambda n: (n.at, -n.to))
    out: list[_Named] = []
    for n in found:
        if not out or n.at >= out[-1].to:
            out.append(n)
    return out


def _readable(text: str, pack: MergedPack, now: date) -> Iterator[_Named]:
    for m in _FIGURES.finditer(text):
        if day := read_whole_date(m.group(), pack):
            yield _Named(*m.span(), day, day)
    for m in _SHORT_YEAR.finditer(text):
        if day := _latest_century(m["start"], m["yy"], pack, now):
            yield _Named(*m.span(), day, day)
    for shape in _WORDED:
        at = 0
        while w := shape.search(text, at):
            odd = "d" not in shape.groupindex and _DAY_BEFORE.search(text, max(0, w.start() - _NEAR), w.start())
            days = None if odd else _worded(w, pack, int(w["y"]))  # "31 February 2021" is no day, so no month either
            at = w.end() if days else w.start() + 1  # a word that is no month may stand before one that is
            if days:
                yield _Named(*w.span(), *days)
    pair = re.compile(rf"{_LONE_YEAR.format('y1')}(?:{_join(pack)}|\s*/\s*)(?P<y2>(?:19|20)\d\d)(?!\w|[/.-]\d)", re.I)
    for m in pair.finditer(text):
        if int(m["y1"]) <= int(m["y2"]):
            yield _Named(*m.span(), date(int(m["y1"]), 1, 1), date(int(m["y2"]), 12, 31))


def _joined(text: str, pack: MergedPack, named: list[_Named], i: int) -> Days:
    """The days of `named[i]`, with a shorter form joined to it on either side ("March to May 2021", "to 2023")."""
    n = named[i]
    first, last = n.first, n.last
    join = _join(pack)
    since = max(named[i - 1].to if i else 0, n.at - _NEAR)
    until = named[i + 1].at if i + 1 < len(named) else len(text)

    def just_before(shape: str) -> re.Match[str] | None:
        return re.compile(rf"{shape}{join}$", re.IGNORECASE).search(text, since, n.at)

    for shape in (_DAY_MONTH, _MONTH_DAY, _MONTH):
        found = just_before(shape)
        days = _worded(found, pack, n.first.year) if found else None
        if found and days and days[0] > n.first:  # "November to February 2021" starts the year before
            days = _worded(found, pack, n.first.year - 1)
        if days:
            return min(first, days[0]), last
    if found := just_before(_LONE_YEAR.format("y")):
        first = min(first, date(int(found["y"]), 1, 1))
    elif found := just_before(_DAY):
        worded = text[n.at : n.to].upper().isupper()  # "3 to 17 May 2021", not "3 to 17/05/2021"
        if n.first == n.last and worded and 0 < int(found["d"]) < n.first.day:
            first = n.first.replace(day=int(found["d"]))
    after = re.compile(rf"{join}(?P<y>(?:19|20)\d\d)(?!\w|[/.-]\d)", re.IGNORECASE).match(text, n.to)
    if after and after.end() <= until:
        last = max(last, date(int(after["y"]), 12, 31))
    return first, last


def _join(pack: MergedPack) -> str:
    words = "|".join(_JOINING.get(pack.language.split("-")[0], ()))
    dash = r"\s*[-\u2013\u2014]\s*"
    return rf"(?:{dash}|\s+(?:{words})\s+)" if words else rf"(?:{dash})"


def _worded(m: re.Match[str], pack: MergedPack, year: int) -> Days | None:
    """The day, or the whole month when no day is given, that a match with its month in words names."""
    month = read_whole_date(f"1 {m['m']} 2000", pack)
    # any other word the parser takes for a time ("week", "yesterday") is counted from today, never the year 2000
    if month is None or (month.year, month.day) != (2000, 1) or not 1000 <= year:
        return None
    day = m.groupdict().get("d")
    length = monthrange(year, month.month)[1]
    if day is None:
        return date(year, month.month, 1), date(year, month.month, length)
    if not 1 <= int(day) <= length:
        return None
    return (date(year, month.month, int(day)),) * 2


def _latest_century(start: str, yy: str, pack: MergedPack, now: date) -> date | None:
    """A date with a two-figure year, in the latest century that is not after today."""
    if not pack.date_order.endswith("Y"):
        return None
    for century in (now.year // 100, now.year // 100 - 1):
        day = read_whole_date(f"{start}{century}{yy}", pack)
        if day and day <= now:
            return day
    return None
