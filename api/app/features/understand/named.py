"""Questions that name a visit by its date (U-075). Code reads the confirmed wording for the date; this is a
mention to show beside the entry, never a link: only the expert links a fact to a question."""

from __future__ import annotations

import calendar
import re
from collections.abc import Sequence
from datetime import date

from app.core.contracts.questions import Question
from app.core.packs import MergedPack


def mentions(text: str, day: date, date_order: str) -> bool:
    """Whether `text` names `day`: in words, in figures in the pack's order, or year first."""
    month = calendar.month_name[day.month]
    d, m, y = f"0?{day.day}", f"0?{day.month}", f"(?:{day.year}|{day.year % 100:02d})"
    first, second = (m, d) if date_order.lower().startswith("m") else (d, m)
    forms = (
        rf"{d}(?:st|nd|rd|th)?\s+(?:{month}|{month[:3]})\.?,?\s+{day.year}",
        rf"(?:{month}|{month[:3]})\.?\s+{d}(?:st|nd|rd|th)?,?\s+{day.year}",
        rf"{first}([./-]){second}\1{y}",
        rf"{day.year}-{day.month:02d}-{day.day:02d}",
    )
    # each form on its own, so the back reference in the figures form keeps its number
    return any(re.search(rf"(?<![\d./-]){form}(?![\d])", text, re.IGNORECASE) for form in forms)


def visit_kinds(pack: MergedPack) -> set[str]:
    """The kinds the pack gives an author: a visit. Read once, not per entry (each read copies the pack's list)."""
    return {str(k["key"]) for k in pack.fact_kinds() if k.get("author_field")}


def naming(day: date | None, questions: Sequence[Question], date_order: str) -> list[Question]:
    """The questions that name this visit's date."""
    return [] if day is None else [q for q in questions if mentions(q.wording, day, date_order)]
