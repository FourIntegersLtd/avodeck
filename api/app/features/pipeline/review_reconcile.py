"""Brings a case's page versions and obligations up to what its pages hold now, and records how far they are
(migration 0170, ninth review 4.3). Runs in a job on the case; a second run with nothing new changes nothing.

Writes the obligations that need no AI: `core` for each entry the expert reads in full (the period of the focus and what
the pack always shows, `core_reason`), and `processing_exception` for a wordless entry, a page whose reading failed and
a page whose entries could not be listed. It also moves obligations to the kept page of a confirmed copy.

The ledger is reconciled only when every page has a current source version, every page read has a current text version
and, with focused review on, the expert has set the period. Never when in doubt. Ids and counts only (rule 6).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.focus import core_reason, on_for_case, version_settings
from app.core.crypto import CaseCrypto
from app.features.pipeline import focus, focus_repo, page_versions, review_obligations

# The pages of the case's bundle that this case holds: its own picture, or no picture yet. A page cut in two is left
# out once its halves have versions.
_PAGES = (
    "select p.id, p.text_source is not null, p.unreadable, p.rotation, p.straightened, a.read_failure,"
    " a.entries_failed_at is not null,"
    " p.image_path is null or split_part(p.image_path, '/', 2) = %(case)s::text,"
    " case when a.duplicate_status = 'confirmed' then p.duplicate_of_page_id end"
    " from app.pages p left join app.page_analysis a on a.page_id = p.id"
    " where p.bundle_id = (select bundle_id from app.cases where id = %(case)s) and not p.quarantined"
    " and not exists (select 1 from app.documents d join app.pages h on h.document_id = d.id"
    " join app.page_source_versions v on v.page_id = h.id where d.split_of_page_id = p.id)"
    " order by p.bundle_page_no"
)


@dataclass(frozen=True)
class _Page:
    id: uuid.UUID
    has_words: bool
    unreadable: bool
    rotation: int
    straightened: bool
    read_failure: str | None
    entries_failed: bool
    ours: bool
    copy_of: uuid.UUID | None


async def reconcile(conn: AsyncConnection, case_id: uuid.UUID, *, crypto: CaseCrypto, pack: Any, event: str) -> None:
    await _splits(conn, case_id)
    cur = await conn.execute(_PAGES, {"case": case_id})
    pages = [_Page(*r) for r in await cur.fetchall()]
    versions: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None]] = {}
    for page in pages:
        found = await _versions(conn, case_id, page, crypto, event)
        if found is not None:
            versions[page.id] = found
    core_known = await _obligations(conn, case_id, pack, pages, versions)
    for page in pages:
        if page.copy_of is not None and page.copy_of in versions:
            await review_obligations.transfer_duplicate(conn, case_id, page.id, page.copy_of)
    done = sum(
        1 for p in pages if p.id in versions and (versions[p.id][1] is not None or (not p.has_words and p.unreadable))
    )
    await _record(conn, case_id, total=len(pages), versioned=len(versions), done=done, core_known=core_known)


async def _splits(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    cur = await conn.execute(
        "select d.split_of_page_id, array_agg(h.id order by h.bundle_page_no) from app.documents d"
        " join app.pages h on h.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.split_of_page_id is not null"
        " group by d.split_of_page_id",
        (case_id,),
    )
    for parent, halves in await cur.fetchall():
        await review_obligations.carry_to_split(conn, case_id, parent, halves)


async def _versions(
    conn: AsyncConnection, case_id: uuid.UUID, page: _Page, crypto: CaseCrypto, event: str
) -> tuple[uuid.UUID, uuid.UUID | None] | None:
    """The page's current source and text versions, made where missing."""
    source = await page_versions.current_source(conn, case_id, page.id)
    if source is None:
        if not page.ours:
            return None
        made = await page_versions.new_source_version(
            conn, case_id, page.id, event, None, rotation=page.rotation, straightened=page.straightened
        )
        if made is None:
            return None
        source = await page_versions.current_source(conn, case_id, page.id)
        assert source is not None
    text = await page_versions.current_text(conn, case_id, page.id)
    if text is None and page.has_words and page.ours:
        words = await page_versions.stored_words(conn, crypto, case_id, page.id)
        from_event = page_versions.BACKFILL if source.legacy else event
        return source.id, await page_versions.new_text_version(conn, case_id, page.id, from_event, words, crypto)
    return source.id, None if text is None else text.id


async def _obligations(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: Any,
    pages: list[_Page],
    versions: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None]],
) -> bool:
    """Writes the core and processing-exception obligations. Returns whether what is core is known."""
    rules, period, core_wanted = focus.Rules.from_pack(pack), None, await on_for_case(conn, case_id)
    if core_wanted:
        settings = await version_settings(conn, case_id)
        if settings is not None and settings.period is not None and settings.period.source == "expert":
            period = settings.period
    cur = await conn.execute(
        "select e.id from app.record_entries e"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and not exists"
        " (select 1 from app.ocr_words w where w.page_id = e.page_id and w.n between e.first_n and e.last_n)",
        (case_id,),
    )
    wordless = {r[0] for r in await cur.fetchall()}

    async def owe(page_id: uuid.UUID, origin: str, label: str, row: focus_repo.EntryRow | None = None) -> None:
        source, text = versions[page_id]
        entry = None if row is None else row.entry_id
        if await review_obligations.known(conn, source, origin, entry):
            return
        await review_obligations.add(
            conn,
            case_id=case_id,
            page_id=page_id,
            source_version_id=source,
            origin=origin,
            label_key=label,
            entry_id=entry,
            entry_kind=None if row is None else row.kind,
            entry_first_n=None if row is None else row.first_n,
            entry_last_n=None if row is None else row.last_n,
            text_version_id=text,
        )

    for row in await focus_repo.entries_to_score(conn, case_id):
        if row.page_id not in versions:
            continue
        if row.entry_id in wordless:
            await owe(row.page_id, review_obligations.PROCESSING, review_obligations.NO_WORDS, row)
        if period is None or row.set_aside:
            continue
        why = core_reason(
            row.event_date,
            row.kind,
            row.source_type,
            period,
            always_kinds=rules.always_kinds,
            always_source_types=rules.always_source_types,
        )
        if why is not None:
            await owe(row.page_id, "core", why, row)
    for page in pages:
        if page.id not in versions:
            continue
        if page.read_failure is not None:  # `ocr_failed`, or a page file that changed and was not read
            await owe(page.id, review_obligations.PROCESSING, review_obligations.OCR_FAILED)
        elif page.entries_failed:
            await owe(page.id, review_obligations.PROCESSING, review_obligations.EXTRACTION_FAILED)
    return period is not None or not core_wanted


async def _record(
    conn: AsyncConnection, case_id: uuid.UUID, *, total: int, versioned: int, done: int, core_known: bool
) -> None:
    """The ledger row. Written only when something in it changes, or a pipeline run has finished since it was
    reconciled."""
    reconciled = core_known and done == total
    await conn.execute(
        "insert into app.case_review_ledgers as l (case_id, initialised_at, reconciled_at, pages_total,"
        " pages_versioned, pages_reconciled)"
        " values (%(case)s, case when %(initialised)s then now() end, case when %(reconciled)s then now() end,"
        " %(total)s, %(versioned)s, %(done)s)"
        " on conflict (case_id) do update set"
        " initialised_at = coalesce(l.initialised_at, excluded.initialised_at),"
        " reconciled_at = excluded.reconciled_at, pages_total = excluded.pages_total,"
        " pages_versioned = excluded.pages_versioned, pages_reconciled = excluded.pages_reconciled, updated_at = now()"
        " where (l.initialised_at is null and excluded.initialised_at is not null)"
        " or (l.reconciled_at is null) <> (excluded.reconciled_at is null)"
        " or (l.pages_total, l.pages_versioned, l.pages_reconciled)"
        " is distinct from (excluded.pages_total, excluded.pages_versioned, excluded.pages_reconciled)"
        " or exists (select 1 from app.jobs j where j.case_id = l.case_id and j.finished_at > l.reconciled_at"
        " and j.kind <> 'compare_copies')",
        {
            "case": case_id,
            "initialised": versioned == total,
            "reconciled": reconciled,
            "total": total,
            "versioned": versioned,
            "done": done,
        },
    )
