"""The days a question's own wording names (WRONG-014), read by code: no AI, and nothing guessed.

A date, a month or a year with a word such as "in" before it, and what is joined to one of them as a period or a list
("from March to May 2021", "2015-2018", "since 2015"), count; the answer runs from the first day named to the last.
Figures are read in the pack's order only. A year with nothing before it does not count: it is as often the name of a
document, a time or an amount. A date of birth, the date of a document ("my letter dated ..."), and a day still to
come, are never days of care. Only the words are
read, never the stored date of birth, which most people on a case may not open: everyone gets the same answer.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.ai.pii import DATE_OF_BIRTH
from app.core.dates import read_whole_date
from app.core.packs import MergedPack

Days = tuple[date, date]
"""The first and the last day, both included."""

_Table = dict[str, tuple[str, ...]]
_OPENS = {"en": (("since",), ("onwards", "onward", "to date", "to now", "to the present", "until now"))}
"""What makes a date the start of a period still running: words before it, and words after it."""

_YEAR_AFTER: _Table = {"en": ("in", "during", "since", "from", "between", "throughout", "until")}
_PART_OF_YEAR: _Table = {"en": ("early", "mid", "late")}
_NOT_YEARS: _Table = {
    "en": ("hours", "hour", "hrs", "hr", "h", "ml", "mls", "mg", "mcg", "g", "units", "steps", "calories")
}
_BIRTH: _Table = {"en": ("born", "birth", "dob", r"d\.o\.b\.?")}
_DOCUMENT: _Table = {"en": ("dated", "letters?", "emails?", "reports?", "statements?", "instructions?", "guidelines?")}
"""Words that make the date after them that of a document, not of care."""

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
_SHORT_YEAR = re.compile(
    r"(?:(?<![\w./])(?P<slashed>\d{1,2}/\d{1,2}/)|(?<![\w./-])(?P<dashed>\d{1,2}-\d{1,2}-))(?P<yy>\d\d)(?![\w/]|[.-]\d(?!\d?/))"
)
_WORDED_SHORT_YEAR = re.compile(rf"(?:{_DAY_MONTH}){_GAP}(?P<yy>\d\d)(?!\w|[/.:-]\d)", re.IGNORECASE)
_MONTH_FIGURES = re.compile(r"(?<![\w./-])(?P<m>\d{1,2})/(?P<y>(?:19|20)\d\d)(?!\w|[/.]\d)")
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


def days_named(text: str, pack: MergedPack, *, today: date | None = None) -> Days | None:
    """The first and last day `text` names, or None when it names none."""
    now = today or datetime.now(ZoneInfo(pack.timezone)).date()
    text = " ".join(text.split())  # the pack's recogniser is slow on a long run of spaces
    for start, end, kind in pack.identifier_recognisers()(text):
        if kind == DATE_OF_BIRTH:
            text = f"{text[:start]}{'#' * (end - start)}{text[end:]}"
    named = [n for n in _standing(text, pack, now) if n.first <= now and not _not_of_care(text, pack, n)]
    if not named:
        return None
    spans = [_joined(text, pack, named, i, now) for i in range(len(named))]
    return min(first for first, _ in spans), min(now, max(last for _, last in spans))


def _words(table: _Table, pack: MergedPack) -> str:
    """The table's words for the pack's language as alternatives; for a language it does not have, nothing matches."""
    return "|".join(table.get(pack.language.split("-")[0], ())) or r"(?!)"


def _not_of_care(text: str, pack: MergedPack, n: _Named) -> bool:
    """Whether the words just before a date make it one of birth, or the date of a document."""
    before = re.compile(
        rf"\b(?:(?:{_words(_BIRTH, pack)})(?:\W+[^\W\d_]+)?|(?:{_words(_DOCUMENT, pack)})(?:\s+[^\W\d_]+){{0,2}})\W*$",
        re.IGNORECASE,
    )
    return before.search(text, max(0, n.at - _NEAR), n.at) is not None


def _standing(text: str, pack: MergedPack, now: date) -> list[_Named]:
    """Every date that can be read by itself, in reading order; of two that overlap, the one that starts first.
    Years are read only where no day or month is: beside one, four figures are as often a time ("1900 to 2000")."""
    found = sorted(_dates(text, pack, now), key=lambda n: (n.at, -n.to))
    out: list[_Named] = []
    for n in found:
        if not out or n.at >= out[-1].to:
            out.append(n)
    return out if any(not _not_of_care(text, pack, n) for n in out) else out + _years(text, pack, now)


def _dates(text: str, pack: MergedPack, now: date) -> Iterator[_Named]:
    for m in _FIGURES.finditer(text):
        if day := read_whole_date(m.group(), pack):
            yield _Named(*m.span(), day, day)
    for m in _SHORT_YEAR.finditer(text):
        if day := _latest_century(m["slashed"] or m["dashed"], m["yy"], pack, now):
            yield _Named(*m.span(), day, day)
    for m in _MONTH_FIGURES.finditer(text):
        if 1 <= int(m["m"]) <= 12:
            month, year = int(m["m"]), int(m["y"])
            yield _Named(*m.span(), date(year, month, 1), date(year, month, monthrange(year, month)[1]))
    for m in _WORDED_SHORT_YEAR.finditer(text):
        for century in (now.year // 100, now.year // 100 - 1):
            days = _worded(m, pack, century * 100 + int(m["yy"]))
            if days and days[0] <= now:
                yield _Named(*m.span(), *days)
                break
    for shape in _WORDED:
        at = 0
        while w := shape.search(text, at):
            odd = "d" not in shape.groupindex and _DAY_BEFORE.search(text, max(0, w.start() - _NEAR), w.start())
            days = None if odd else _worded(w, pack, int(w["y"]))  # "31 February 2021" is no day, so no month either
            at = w.end() if days else w.start() + 1  # a word that is no month may stand before one that is
            if days:
                yield _Named(*w.span(), *days)


def _years(text: str, pack: MergedPack, now: date) -> list[_Named]:
    """Years written as a time of care: two joined ("2015 to 2018", "2019/20"), or one after a word such as "in"."""
    no_unit = rf"(?!\w|[/.-]\d|\s*(?:{_words(_NOT_YEARS, pack)})\b)"
    part = rf"(?:(?:{_words(_PART_OF_YEAR, pack)})[\s-]+)?"
    shape = re.compile(
        rf"{_LONE_YEAR.format('y1')}(?:(?:{_join(pack)}|\s*/\s*)(?P<y2>(?:19|20)\d\d)|/(?P<yy>\d\d)){no_unit}"
        rf"|\b(?:{_words(_YEAR_AFTER, pack)})\s+{part}(?P<one>(?:19|20)\d\d)(?!{_join(pack)}\d){no_unit}",
        re.IGNORECASE,
    )
    out = []
    for m in shape.finditer(text):
        first = int(m["one"] or m["y1"])
        last = first if m["one"] else int(m["y2"] or f"{first // 100}{m['yy']}")
        if first <= last <= now.year:
            out.append(
                _Named(m.start("one") if m["one"] else m.start(), m.end(), date(first, 1, 1), date(last, 12, 31))
            )
    return out


def _joined(text: str, pack: MergedPack, named: list[_Named], i: int, now: date) -> Days:
    """The days of `named[i]` with what is joined to it: shorter forms before it ("3, 10 and 17 May 2021", "March to
    May 2021"), a year after it ("to 2023"), or words that leave the period open ("since", "onwards")."""
    n = named[i]
    first, last = n.first, n.last
    join = _join(pack)
    since = named[i - 1].to if i else 0
    until = named[i + 1].at if i + 1 < len(named) else len(text)
    at, link = n.at, join
    while found := _shorter_before(text, pack, link, max(since, at - _NEAR), at, n, first):
        first, at = found
        link = rf"(?:{join}|,\s*)"  # once two are joined, what stands before with a comma is of the same list
    after = re.compile(rf"{join}(?P<y>(?:19|20)\d\d)(?!\w|[/.-]\d)", re.IGNORECASE).match(text, n.to)
    if after and after.end() <= until:
        return first, max(last, date(int(after["y"]), 12, 31))
    before_it, after_it = _OPENS.get(pack.language.split("-")[0], ((), ()))
    opened = before_it and re.compile(rf"\b(?:{'|'.join(before_it)})\W+(?:[^\W\d_]+\W+){{0,2}}$", re.IGNORECASE).search(
        text, max(since, at - _NEAR), at
    )
    if after_it and re.compile(rf"\W+(?:{'|'.join(after_it)})\b", re.IGNORECASE).match(text, n.to):
        return first, now
    ends_later = i + 1 < len(named) and re.compile(join, re.IGNORECASE).fullmatch(text, n.to, until)
    return first, now if opened and not ends_later else last


def _shorter_before(
    text: str, pack: MergedPack, link: str, since: int, at: int, n: _Named, first: date
) -> tuple[date, int] | None:
    """(its first day, where it stands) for a form without its own year joined just before `at`."""

    def just_before(shape: str) -> re.Match[str] | None:
        return re.compile(rf"{shape}{link}$", re.IGNORECASE).search(text, since, at)

    for shape in (_DAY_MONTH, _MONTH_DAY, _MONTH):
        found = just_before(shape)
        days = _worded(found, pack, first.year) if found else None
        if found and days and days[0] > first:  # "November to February 2021" starts the year before
            days = _worded(found, pack, first.year - 1)
        if found and days:
            return days[0], found.start()
    if found := just_before(r"(?<![\w./-])(?P<short>\d{1,2}/\d{1,2})"):  # "15/05 and 17/05/2021"
        day = read_whole_date(f"{found['short']}/{first.year}", pack) if pack.date_order.endswith("Y") else None
        if day and day <= first:
            return day, found.start()
    if (found := just_before(_LONE_YEAR.format("y"))) and int(found["y"]) <= first.year:
        return date(int(found["y"]), 1, 1), found.start()
    worded = text[n.at : n.to].upper().isupper()  # "3 to 17 May 2021", not "3 to 17/05/2021"
    if n.first == n.last and worded and (found := just_before(_DAY)) and 0 < int(found["d"]) < first.day:
        return first.replace(day=int(found["d"])), found.start()
    return None


def _join(pack: MergedPack) -> str:
    """What stands between two dates of one period: the pack's `period_joining_words`, or a dash in any language."""
    said = pack.vocabulary.get("period_joining_words")
    words = "|".join(re.escape(str(w)) for w in said) if isinstance(said, list) else ""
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
