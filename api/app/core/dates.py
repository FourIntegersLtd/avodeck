"""A whole date a person wrote, read in the case pack's date order (rule 11)."""

from __future__ import annotations

import re
from datetime import date

import dateparser

from app.core.packs import MergedPack

_NUMBERS = re.compile(r"(\d{1,4})(?:\s*[./-]\s*|\s+)(\d{1,2})(?:\s*[./-]\s*|\s+)(\d{1,4})")
_GAP = r"[\s.,/\-]+"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_MONTH = r"[^\W\d_]{3,}"
# A date with its month written as a word. Only these shapes reach the parser that knows month names: given
# anything else it guesses which number is the day.
_WORDED = re.compile(
    rf"(?:{_DAY}{_GAP}(?:of\s+)?{_MONTH}|{_MONTH}{_GAP}{_DAY}){_GAP}\d{{4}}|\d{{4}}{_GAP}{_MONTH}{_GAP}{_DAY}", re.I
)
_TRAILING = " .,;:!?"


def read_whole_date(text: str, pack: MergedPack) -> date | None:
    """A day, month and four-figure year, or None. Numbers are read in the pack's order (or year first) and
    never in another order when a month or day cannot be: nothing is guessed."""
    written = text.strip().rstrip(_TRAILING)
    if numbers := _NUMBERS.fullmatch(written):
        parts = numbers.groups()
        named = dict(zip("YMD" if len(parts[0]) == 4 else pack.date_order, parts, strict=True))
        if len(named["Y"]) != 4 or int(named["Y"]) < 1000:
            return None
        try:
            return date(int(named["Y"]), int(named["M"]), int(named["D"]))
        except ValueError:
            return None
    if not _WORDED.fullmatch(written):
        return None
    got = dateparser.parse(
        written,
        languages=[pack.language.split("-")[0]],
        settings={"DATE_ORDER": pack.date_order, "REQUIRE_PARTS": ["day", "month", "year"], "STRICT_PARSING": True},
    )
    return got.date() if got and got.year >= 1000 else None
