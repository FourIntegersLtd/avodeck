"""How the records transcript is arranged for reading, shared by the PDF and the Word copy (ADR 0035).

Only arranges data: numbered sections, entries grouped by year and month, the summary table and the appendix
letters. It draws nothing, adds no words of the record (rule 1) and logs nothing (rule 6). Labels come from the
pack's keys (rule 11).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.features.reader.transcript import TranscriptEntry
from app.features.reader.transcript_layout import Layout, Section, printed_words
from app.features.reader.transcript_words import label_text, show_date, word


@dataclass(frozen=True)
class Month:
    month: int | None  # None when the year is None
    entries: list[TranscriptEntry]


@dataclass(frozen=True)
class Year:
    year: int | None  # None = "No date", always last
    months: list[Month]
    date_to_check: bool = False  # its entries' dates need checking: the heading says so


@dataclass(frozen=True)
class SummaryRow:
    number: int  # 1-based section number
    label: str  # plain words
    entries: int
    pages: int
    date_from: str  # "" when the section has no dated entry
    date_to: str


def numbered(layout: Layout) -> list[tuple[int, Section]]:
    return list(enumerate(layout.sections, start=1))


def by_year(entries: list[TranscriptEntry]) -> list[Year]:
    """Groups consecutive runs by year and then month, keeping the given order (date order, undated last). An entry
    whose date needs checking is in a run of its own, so it never sits under a year as if it were certain."""
    years: list[tuple[int | None, bool, list[tuple[int | None, list[TranscriptEntry]]]]] = []
    for e in entries:
        year = e.event_date.year if e.event_date else None
        month = e.event_date.month if e.event_date else None
        unsure = year is not None and e.date_basis == "please_check"
        if not years or years[-1][:2] != (year, unsure):
            years.append((year, unsure, []))
        months = years[-1][2]
        if not months or months[-1][0] != month:
            months.append((month, []))
        months[-1][1].append(e)
    return [Year(y, [Month(m, es) for m, es in months], unsure) for y, unsure, months in years]


def summary(layout: Layout, *, date_order: str, language: str) -> list[SummaryRow]:
    rows: list[SummaryRow] = []
    for number, section in numbered(layout):
        dated = [e.event_date for e in section.entries if e.event_date is not None and e.date_basis != "please_check"]
        rows.append(
            SummaryRow(
                number,
                label_text(section.label),
                len(section.entries),
                len({e.page_no for e in section.entries}),
                show_date(min(dated), date_order, language) if dated else "",
                show_date(max(dated), date_order, language) if dated else "",
            )
        )
    return rows


def year_heading(year: Year, language: str) -> str:
    """The heading a year's run of entries goes under, in both copies of the file."""
    if year.year is None:
        return word(language, "undated")
    return f"{year.year} · {word(language, 'date_check')}" if year.date_to_check else str(year.year)


def appendix_letters(layout: Layout) -> dict[str, str]:
    """Appendix letters in order: no entries, unread, then the pictures (which always exist)."""
    present = [
        key
        for key, there in (
            ("no_entries", bool(layout.no_entry_pages)),
            ("unread", bool(layout.unread_pages)),
            ("pictures", True),
        )
        if there
    ]
    return {key: chr(ord("A") + i) for i, key in enumerate(present)}


def ensure_complete(layout: Layout) -> None:
    """Never builds a file that leaves out or repeats a word the computer read: the count it was given must match
    the words printed, and (when there is one) the words really laid out. Says nothing of the record (rule 6)."""
    cov = layout.coverage
    laid_out = printed_words([e for section in layout.sections for e in section.entries], layout.picture_words)
    if cov.words_read != cov.words_printed or (cov.words_read and cov.words_read != laid_out):
        raise ValueError("The transcript would not print every word the computer read once.")
