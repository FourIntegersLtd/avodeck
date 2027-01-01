"""Brings a case's page versions and obligations up to what its pages hold now, and records how far they are
(migration 0182, ninth review 4.3). Runs in a job on the case; a second run with nothing new changes nothing.

Writes the obligations that need no AI: `core` for each entry the expert reads in full (the period of the focus and what
the pack always shows, `core_reason`), and `processing_exception` for a wordless entry, a page whose reading failed and
a page whose entries could not be listed. It also moves obligations to the kept page of a confirmed copy.

The ledger is reconciled only when every file is split into pages, every page has a current source version, every page
has its words, a current text version and was searched for entries (or failed to be), no other run is under way and,
with focused review on, the expert has set the period. The row records what core was worked out under (`core_basis`,
migration 0188), so a later change leaves it untrusted. Never when in doubt. A run takes the mark off as it
starts (`started`), so a run that stops half-way leaves none. It names the job that reconciled, whose own end comes
after and is no reason to doubt it. Ids and counts only (rule 6).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.focus import core_basis, core_reason, version_settings
from app.core.contracts.set_aside import set_aside_sql
from app.core.crypto import CaseCrypto
from app.features.pipeline import focus, focus_repo, page_versions, repo, review_obligations

# The pages of the case's bundle that this case holds: its own picture, or no picture yet. A page cut in two is left
# out once its halves have versions.
_RUNS = ("process_bundle", "process_pages", "reprocess_case", "retry_unread_pages", "extract_entries")
_PAGES = (
    "select p.id, p.text_source is not null, p.unreadable, p.rotation, p.straightened, a.read_failure,"
    " a.entries_failed_at is not null,"
    " p.image_path is null or split_part(p.image_path, '/', 2) = %(case)s::text,"
    " case when a.duplicate_status = 'confirmed' then p.duplicate_of_page_id end,"
    f" {set_aside_sql('p')} or (a.extracted_at is not null"
    " and (a.entries_extracted_at is not null or a.entries_failed_at is not null))"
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
    searched: bool | None  # for entries, or set aside, so that nothing is looked for on it


async def started(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """A run starts (again) and may change pages: the case is not reconciled until a job reconciles it."""
    await conn.execute(
        "update app.case_review_ledgers set reconciled_at = null, reconciled_job_id = null"
        " where case_id = %s and reconciled_at is not null",
        (case_id,),
    )


async def failed(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """A reconciliation failed: the case is not reconciled, and housekeeping queues it once more (0182)."""
    await conn.execute(
        "insert into app.case_review_ledgers (case_id, pages_total, pages_versioned, pages_reconciled)"
        " select c.id, count(p.id), 0, 0 from app.cases c left join app.pages p on p.bundle_id = c.bundle_id"
        " where c.id = %s group by c.id on conflict (case_id) do update set initialised_at = null,"
        " reconciled_at = null, reconciled_job_id = null, core_basis = null, updated_at = now()",
        (case_id,),
    )


@dataclass(frozen=True)
class _Current:
    source: uuid.UUID
    legacy: bool
    text: uuid.UUID | None


async def reconcile(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    *,
    crypto: CaseCrypto,
    pack: Any,
    event: str,
    job_id: uuid.UUID | None = None,
) -> None:
    """`job_id`: the job this runs in."""
    given = review_obligations.Given(conn, case_id)
    await _splits(conn, case_id, given)
    cur = await conn.execute(_PAGES, {"case": case_id})
    pages = [_Page(*r) for r in await cur.fetchall()]
    versions: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None]] = {}
    current = await _current(conn, case_id)
    for page in pages:
        found = await _versions(conn, case_id, page, current.get(page.id), crypto, event)
        if found is not None:
            versions[page.id] = found
    basis = await core_basis(conn, case_id, pack)
    await _obligations(conn, case_id, pack, basis, pages, versions)
    for page in pages:
        if page.copy_of is not None and page.copy_of in versions:
            await review_obligations.transfer_duplicate(conn, case_id, page.id, page.copy_of, given)
    done = sum(
        1
        for p in pages
        if p.id in versions
        and (
            (p.has_words and versions[p.id][1] is not None and (p.searched or p.read_failure))
            or (not p.has_words and p.unreadable)
        )
    )
    known = not basis.startswith("unset:") and not await _unfinished(conn, case_id, job_id)
    await _record(
        conn, case_id, total=len(pages), versioned=len(versions), done=done, known=known, basis=basis, job_id=job_id
    )


async def _unfinished(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID | None) -> bool:
    """Whether pages are still to come or to change: a file not split yet, or a run reading pages beside this job
    (ADR 0038). One that is queued or paused takes the mark off when it starts, and what it left undone shows on the
    pages."""
    if await repo.clean_unsplit(conn, case_id):
        return True
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = any(%s)"
        " and status = 'running' and id is distinct from %s)",
        (case_id, list(_RUNS), job_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def _splits(conn: AsyncConnection, case_id: uuid.UUID, given: review_obligations.Given | None = None) -> None:
    given = given or review_obligations.Given(conn, case_id)
    cur = await conn.execute(
        "select d.split_of_page_id, array_agg(h.id order by h.bundle_page_no) from app.documents d"
        " join app.pages h on h.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.split_of_page_id is not null"
        " group by d.split_of_page_id",
        (case_id,),
    )
    for parent, halves in await cur.fetchall():
        await review_obligations.carry_to_split(conn, case_id, parent, halves, given)


async def _current(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, _Current]:
    """The current versions of every page that has a picture version, in one query: most runs change few pages."""
    cur = await conn.execute(
        "select s.page_id, s.id, s.legacy, t.id from app.page_source_versions s left join app.page_text_versions t"
        " on t.page_id = s.page_id and t.case_id = s.case_id and t.superseded_at is null"
        " where s.case_id = %s and s.superseded_at is null",
        (case_id,),
    )
    return {r[0]: _Current(r[1], r[2], r[3]) for r in await cur.fetchall()}


async def _versions(
    conn: AsyncConnection, case_id: uuid.UUID, page: _Page, current: _Current | None, crypto: CaseCrypto, event: str
) -> tuple[uuid.UUID, uuid.UUID | None] | None:
    """The page's current source and text versions, made where missing."""
    if current is None:
        if not page.ours:
            return None
        made = await page_versions.new_source_version(
            conn, case_id, page.id, event, None, rotation=page.rotation, straightened=page.straightened
        )
        if made is None:
            return None
        current = _Current(made, False, None)
    if current.text is None and page.has_words and page.ours:
        words = await page_versions.stored_words(conn, crypto, case_id, page.id)
        from_event = page_versions.BACKFILL if current.legacy else event
        return current.source, await page_versions.new_text_version(conn, case_id, page.id, from_event, words, crypto)
    return current.source, current.text


async def _obligations(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: Any,
    basis: str,
    pages: list[_Page],
    versions: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None]],
) -> None:
    """Writes the core and processing-exception obligations. `basis`: what is core today (`core_basis`)."""
    rules, period = focus.Rules.from_pack(pack), None
    if basis.startswith("on:"):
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
    cur = await conn.execute(
        "select source_version_id, origin, entry_id from app.page_review_obligations"
        " where case_id = %s and issue_id is null",
        (case_id,),
    )
    known = {(r[0], r[1], r[2]) for r in await cur.fetchall()}  # whatever words each was judged on

    async def owe(page_id: uuid.UUID, origin: str, label: str, row: focus_repo.EntryRow | None = None) -> None:
        source, text = versions[page_id]
        entry = None if row is None else row.entry_id
        if (source, origin, entry) in known:
            return
        known.add((source, origin, entry))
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


async def _record(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    *,
    total: int,
    versioned: int,
    done: int,
    known: bool,
    basis: str,
    job_id: uuid.UUID | None,
) -> None:
    """The ledger row. Written only when something in it changes, or when a job other than the one it names has
    finished since it was reconciled. `compare_copies` and `reconcile_review` are the jobs that reconcile by themselves,
    so their end is no such reason."""
    reconciled = known and done == total
    await conn.execute(
        "insert into app.case_review_ledgers as l (case_id, initialised_at, reconciled_at, reconciled_job_id,"
        " pages_total, pages_versioned, pages_reconciled, core_basis, core_code_version)"
        " values (%(case)s, case when %(initialised)s then now() end, case when %(reconciled)s then now() end,"
        " case when %(reconciled)s then %(job)s::uuid end,"
        " %(total)s, %(versioned)s, %(done)s, %(basis)s, (select code_version from app.jobs where id = %(job)s::uuid))"
        " on conflict (case_id) do update set"
        " initialised_at = coalesce(l.initialised_at, excluded.initialised_at),"
        " reconciled_at = excluded.reconciled_at, reconciled_job_id = excluded.reconciled_job_id,"
        " pages_total = excluded.pages_total,"
        " pages_versioned = excluded.pages_versioned, pages_reconciled = excluded.pages_reconciled,"
        " core_basis = excluded.core_basis, core_code_version = excluded.core_code_version, updated_at = now()"
        " where (l.initialised_at is null and excluded.initialised_at is not null)"
        " or (l.reconciled_at is null) <> (excluded.reconciled_at is null)"
        " or l.core_basis is distinct from excluded.core_basis"
        " or (excluded.core_basis <> 'off' and l.core_code_version is distinct from excluded.core_code_version)"
        " or (l.pages_total, l.pages_versioned, l.pages_reconciled)"
        " is distinct from (excluded.pages_total, excluded.pages_versioned, excluded.pages_reconciled)"
        " or exists (select 1 from app.jobs j where j.case_id = l.case_id"
        " and j.kind not in ('compare_copies', 'reconcile_review')"
        " and j.id is distinct from l.reconciled_job_id and j.finished_at > l.reconciled_at)",
        {
            "case": case_id,
            "job": job_id,
            "initialised": versioned == total,
            "reconciled": reconciled,
            "total": total,
            "versioned": versioned,
            "done": done,
            "basis": basis,
        },
    )
