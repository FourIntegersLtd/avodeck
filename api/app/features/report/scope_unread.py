"""What the software could not read reliably, as the "What I reviewed" appendix states it (WRONG-006).

Two counts, each the one a screen shows, so the report never gives a smaller figure than the expert was shown:

- pages with no facts listed, told apart as not read properly and nothing to list (the bundle screen, slice A's
  `no_fact_pages`). No shared contract gives them, so `pages_with_no_facts` asks the same question of the tables;
  `test_report_unreadable_counts.py` holds the two to the same answer, page by page.
- entries in the group "Could not be read reliably" (the reading order), from the focus contract.

Neither is about what the expert read: the pages the computer could not read, that nobody typed in and the expert has
not read, are counted in `assemble.review_scope`.
Counts only, no page text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.core.contracts import focus
from app.core.contracts.set_aside import not_set_aside_sql
from app.features.report.words import by_number, counted, word

# A copy nobody has confirmed that the bundle and copies screens show as set aside: the software suggested it, having
# matched the words, and the page it copies is still in the records. The bundle screen does not list it among the pages
# with no facts (slice A's `SHOWN_AS_COPY`, WRONG-008), so the report does not count it either, and says how many it
# left out (`SoftwareUnread.copies`). A copy only a person suggested stays counted until the expert decides. A confirmed
# copy is set aside already. Needs `p` and `a`.
_SHOWN_AS_COPY = (
    "(p.duplicate_of_page_id is not null and coalesce(a.duplicate_status, '') = 'suggested' and a.duplicate_by is null"
    " and exists (select 1 from app.pages o where o.id = p.duplicate_of_page_id and not o.quarantined))"
)


@dataclass(frozen=True)
class SoftwareUnread:
    """`entries` is 0 until the version's records are sorted: which entries are hard to read is not known before."""

    pages_failed: int = 0
    pages_empty: int = 0
    entries: int = 0
    copies: int = 0  # pages with no facts left out of the two page counts: the software suggested each as a copy


async def _no_fact_rows(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[int, bool, bool]]:
    """Each page with no facts listed that is not set aside, as (page number, not read properly, shown as a copy set
    aside). A page for which `_SHOWN_AS_COPY` has no answer is left out, as the bundle screen leaves it out."""
    cur = await conn.execute(
        "select p.bundle_page_no, p.unreadable or a.extracted_at is null or a.entries_failed_at is not null"
        " or coalesce(a.reason, '') in ('ocr_failed', 'altered', 'invalid_output', 'not_in_words'), "
        + _SHOWN_AS_COPY
        + " from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and "
        + not_set_aside_sql("p")
        + " and "
        + _SHOWN_AS_COPY
        + " is not null"
        " and (a.extracted_at is not null or (p.unreadable and p.image_path is null))"
        " and not exists (select 1 from app.facts f where f.page_id = p.id and f.case_id = %s"
        " and coalesce(f.withdrawn_reason, '') not in ('replaced', 'reread', 'duplicate'))"
        " order by p.bundle_page_no",
        (case_id, case_id),
    )
    return [(int(n), bool(failed), bool(copy)) for n, failed, copy in await cur.fetchall()]


async def pages_with_no_facts(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[list[int], list[int]]:
    """Page numbers with no facts listed, as (not read properly, nothing to list). A page still to be processed is in
    neither, and nor is one set aside or shown as a copy set aside (`_SHOWN_AS_COPY`). A fact the expert rejected was
    still listed; one a second reading took back, or a second copy of the same fact, was not. A page split in two still
    counts as listed.
    Facts of another case with the same records are not looked at, so the worker and a person on both cases agree."""
    rows = [(n, failed) for n, failed, copy in await _no_fact_rows(conn, case_id) if not copy]
    return [n for n, failed in rows if failed], [n for n, failed in rows if not failed]


async def software_unread(conn: AsyncConnection, case_id: uuid.UUID, version: focus.FocusVersion) -> SoftwareUnread:
    rows = await _no_fact_rows(conn, case_id)
    failed = sum(1 for _, bad, copy in rows if bad and not copy)
    empty = sum(1 for _, bad, copy in rows if not bad and not copy)
    bands = await focus.entry_bands(conn, case_id, version.version)
    return SoftwareUnread(failed, empty, bands.counts.get("unreadable", 0), sum(1 for *_, copy in rows if copy))


def unread_lines(found: SoftwareUnread, language: str) -> list[str]:
    """One sentence for each count, then what they are, then the pages the page counts left out because the software
    suggested them as copies (their entries are still counted). A count of none is left out: it says what the software
    noticed, not that everything else was read well."""
    out = []
    failed, empty = found.pages_failed, found.pages_empty
    if failed and empty:
        out.append(
            word(
                language,
                "scope_software_pages",
                total=counted(language, "page", failed + empty),
                failed=counted(language, "page", failed),
                empty=counted(language, "page", empty),
            )
        )
    elif failed or empty:
        out.append(
            word(
                language,
                "scope_software_pages_failed" if failed else "scope_software_pages_empty",
                pages=counted(language, "page", failed or empty),
                them=by_number(language, "them", failed or empty),
            )
        )
    if found.entries:
        out.append(
            word(
                language,
                "scope_software_entries",
                entries=counted(language, "entry", found.entries),
                each=by_number(language, "scope_software_each", found.entries),
            )
        )
    key = "scope_software_copies_one" if found.copies == 1 else "scope_software_copies_other"
    left_out = [word(language, key, n=found.copies)] if found.copies else []
    return [*out, word(language, "scope_software_about"), *left_out] if out else left_out
