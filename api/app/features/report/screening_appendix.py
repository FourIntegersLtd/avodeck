"""What the "What I reviewed" appendix says about the AI screening (flag `FOCUS_OBLIGATIONS`).

Why each page had to be read and which read satisfied it, the pages the screening marked `may` that the expert did not
open, the pages an earlier run marked `clear` and the final one did not, and the clear-share warning. Facts and counts
only: nothing says whether a page mattered. Until the report is served, a page the expert has not read is a page
number and nothing else; the issue of a `may` page is added to the served appendix only.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection

from app.core.contracts import focus
from app.core.contracts.record_entries import entries_for_case
from app.core.contracts.review_obligations import ObligationRecord, ledger_state, obligation_history
from app.core.packs import MergedPack
from app.features.report.words import counted, long_date, page_ranges, word

# `label_key` of the core and processing-exception obligations the pipeline writes; anything else is said generally.
_LABELS = frozenset({"period", "undated", "kind", "source", "no_words", "ocr_failed", "extraction_failed", "too_long"})


@dataclass(frozen=True)
class Screening:
    """The screening as it stands. Page ids only. `may`: pages with a current `may`. `dropped`: pages an earlier answer
    marked `clear` and no current one does. `clear` of `screened` entries is the share the warning is about."""

    may: frozenset[uuid.UUID]
    dropped: frozenset[uuid.UUID]
    clear: int
    screened: int
    may_by_issue: Mapping[uuid.UUID, frozenset[uuid.UUID]]  # issue id: its `may` pages

    def above(self, threshold: float | None) -> bool:
        return threshold is not None and self.screened > 0 and self.clear / self.screened > threshold


async def screening(conn: AsyncConnection, case_id: uuid.UUID) -> Screening:
    """The current answer for an entry is the latest one, while the entry is there and its words have not changed."""
    results = await focus.screening_results(conn, case_id)
    live = {e.id for e in await entries_for_case(conn, case_id)}
    latest = {r.entry_id: r for r in results}
    current = [r for r in latest.values() if r.entry_id in live and r.words_current and r.status == "read"]
    clear = {r.page_id for r in current if r.grade == "clear"}
    by_issue: dict[uuid.UUID, set[uuid.UUID]] = {}
    for r in current:
        for issue_id, grade in r.issue_grades:
            if grade == "may":
                by_issue.setdefault(issue_id, set()).add(r.page_id)
    return Screening(
        may=frozenset(r.page_id for r in current if r.grade == "may").union(*by_issue.values()),
        may_by_issue={issue: frozenset(pages) for issue, pages in by_issue.items()},
        dropped=frozenset(r.page_id for r in results if r.grade == "clear" and r.run_finished) - clear,
        clear=sum(1 for r in current if r.grade == "clear"),
        screened=len(current),
    )


@dataclass(frozen=True)
class SignOff:
    """What the sign-off screen says about the screening: numbers only, never an issue or a page's grade beyond the
    count of `may` pages not opened. The share's two counts are given only when it is over the pack's limit."""

    may_pages: list[int]
    share: tuple[int, int] | None


async def sign_off(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    *,
    page_nos: Mapping[uuid.UUID, int],
    seen: Collection[uuid.UUID],
) -> SignOff:
    found = await screening(conn, case_id)
    share = (found.clear, found.screened) if found.above(pack.ai_screening().clear_share_warning) else None
    return SignOff(sorted(page_nos[p] for p in found.may - set(seen) if p in page_nos), share)


async def appendix_lines(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    *,
    page_nos: Mapping[uuid.UUID, int],
    seen: Collection[uuid.UUID],
    by_issue: bool = False,
) -> list[str]:
    """`page_nos`: every page of the records, those set aside included. `seen`: the pages the named expert read or
    opened. `by_issue`: also list the `may` pages under each issue, for the served appendix only."""
    language = pack.language
    out: list[str] = []
    issues = {i.id: i.number for i in await focus.focus_issues(conn, case_id)}
    history = await obligation_history(conn, case_id)
    if not await ledger_state(conn, case_id):
        out.append(word(language, "screening_incomplete"))
    if history:
        out.append(word(language, "screening_rows_head"))
        in_page_order = sorted(history, key=lambda o: page_nos.get(o.page_id, 0))  # then the order they arose
        out += [_row(o, pack, page_nos, issues) for o in in_page_order]
    found = await screening(conn, case_id)
    unopened = sorted(page_nos[p] for p in found.may - set(seen) if p in page_nos)
    if unopened:
        pages = counted(language, "page", len(unopened))
        out.append(word(language, "screening_may", pages=pages, numbers=page_ranges(unopened)))
        if by_issue:
            out += _may_by_issue(found, language, issues, page_nos, seen)
    dropped = sorted(page_nos[p] for p in found.dropped if p in page_nos)
    if dropped:
        out.append(word(language, "screening_earlier", numbers=page_ranges(dropped)))
    if found.above(pack.ai_screening().clear_share_warning):
        out.append(word(language, "screening_share", clear=found.clear, screened=found.screened))
    return out


def _may_by_issue(
    found: Screening,
    language: str,
    issues: Mapping[uuid.UUID, int],
    page_nos: Mapping[uuid.UUID, int],
    seen: Collection[uuid.UUID],
) -> list[str]:
    """One line for each confirmed issue with an unopened `may` page; a page under two issues is in both."""
    out = []
    for issue_id, number in sorted(issues.items(), key=lambda i: i[1]):
        pages = found.may_by_issue.get(issue_id, frozenset())
        numbers = sorted(page_nos[p] for p in pages - set(seen) if p in page_nos)
        if numbers:
            out.append(word(language, "screening_may_issue", number=number, numbers=page_ranges(numbers)))
    return out


def _row(
    o: ObligationRecord, pack: MergedPack, page_nos: Mapping[uuid.UUID, int], issues: Mapping[uuid.UUID, int]
) -> str:
    language = pack.language
    page = page_nos.get(o.page_id, 0)
    if o.disposition == "page_removed" and o.disposed_at is not None:
        return word(language, "screening_removed", page=page, date=_date(pack, o.disposed_at))
    if o.disposition == "transferred":
        to = sorted({page_nos.get(p, 0) for p in o.moved_to})
        if to == [page]:
            return word(language, "screening_new_picture", page=page)
        return word(language, "screening_moved", page=page, numbers=page_ranges(to))
    if o.read_at is None:  # why a page not yet read is on the list is not said before it is read
        return word(language, "screening_open", page=page)
    if o.origin == "ai_positive":
        number = issues.get(o.issue_id) if o.issue_id else None
        why = (
            word(language, "screening_why_ai")
            if number is None
            else word(language, "screening_why_ai_issue", number=number)
        )
    else:
        why = word(language, f"screening_why_{o.label_key}" if o.label_key in _LABELS else "screening_why_other")
    local = o.read_at.astimezone(ZoneInfo(pack.timezone))
    return word(language, "screening_read", page=page, why=why, date=_date(pack, o.read_at), time=f"{local:%H:%M}")


def _date(pack: MergedPack, at: datetime) -> str:
    return long_date(pack.language, pack.date_order, at.astimezone(ZoneInfo(pack.timezone)).date())
