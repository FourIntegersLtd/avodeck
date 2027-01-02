"""Slice A's routes (architecture 5.2): bundle summary, duplicates, thumbnails, missing items.

- `GET /v1/cases/{id}/bundle/summary`: page counts by source, copies, unreadable pages, gaps, open
  missing items, each document's provenance and what each bundle version added.
- `GET /v1/cases/{id}/bundle/sorted`: pages grouped by the pack's sources, then by printed date
  (never from facts), each with its own unchanged number; pages set aside as not this person's are
  left out.
- `PATCH /v1/cases/{id}/documents/{doc_id}`: how the records were obtained and when they arrived.
- `GET /v1/cases/{id}/bundle/versions`: what each delivery of records added.
- `POST /v1/cases/{id}/documents/append`: appended files form one new bundle version and their
  pages are processed (202 + job); files already cut into pages cannot be regrouped (409).
- `POST /v1/cases/{id}/instructing-party-requests/draft`: the pack's request wording listing the open
  missing items and the unreadable pages needing a clearer copy, with names, dates of birth and
  identifiers stripped. Plain code, no model.
- `POST /v1/cases/{id}/instructing-party-requests`: with `sent=false` only returns the link and notes that a
  draft was opened; with `sent=true` (the expert says it was sent) logs the text (sealed, append-only) and
  returns a `mailto:` link; the open items it lists become `requested`. Listing quarantined pages
  (`quarantined_page_ids`) lets their images and text be deleted on the next daily run.
- `POST /v1/cases/{id}/pages/{page_id}/quarantine` `{reason}`: "not this person's record". An
  assistant only suggests; the named expert confirms: the page keeps its number, leaves reading,
  extraction and the summary, and its facts are rejected.
- `DELETE /v1/cases/{id}/pages/{page_id}/quarantine` (named expert): dismisses a suggestion, or
  undoes a quarantine (verified facts are verified again; the page is read again, 202-style job).
  After the daily schedule has deleted the page's image and text it cannot be undone (409).
- `POST /v1/cases/{id}/pages/{page_id}/replace` `{document_id}`: a clearer copy, uploaded as later
  records, supersedes the page once cut into pages; nothing moves to it by itself.
- `POST /v1/cases/{id}/process` (202 + job): processes whatever is not done yet.
- `POST /v1/cases/{id}/process/cancel`: stops processing at the next page boundary; finished pages
  are kept and the job ends `paused` with reason `cancelled`.
- `POST /v1/cases/{id}/reprocess` (202 + job): the opt-in to extract every page again with the
  cell's current model; earlier unverified suggestions are superseded, verified facts never change.

- `GET /v1/cases/{id}/duplicates`: each page set aside as a copy, the page it copies and its review.
- `PUT /v1/cases/{id}/pages/{page_id}/duplicate` `{copy_of_page_no}`: sets a page aside as a copy of another.
- `PATCH /v1/cases/{id}/pages/{page_id}/duplicate` (If-Match): `confirm` keeps it set aside; `undo`
  restores the page with everything found on it, and it is never set aside again (F13).
- `GET /v1/cases/{id}/pages/{page_no}/thumbnail`: the page's small picture, never cached.
- `GET /v1/cases/{id}/missing-items`: documents pages mention that the bundle does not hold.
- `PATCH /v1/cases/{id}/missing-items/{item_id}` (If-Match): `not_available` with a reason, `open`
  again, or `received` naming a page added after the item was listed (state-machines "Missing
  item"); `requested` is set only by sending a request (08b).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import re
import uuid
from typing import Annotated, NoReturn
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Depends, Request, Response
from psycopg.errors import InsufficientPrivilege

from app.core import audit, sandbox
from app.core.ai import pii
from app.core.auth.access import CaseAccess, require_case_access
from app.core.config import cost_guard, pipeline_progressive_ready
from app.core.contracts import record_entries
from app.core.contracts.instructing_parties import instructing_party_contacts
from app.core.contracts.pipeline import PROCESS_BUNDLE, PROCESS_PAGES
from app.core.contracts.review_obligations import ledger_state
from app.core.crypto import CaseCrypto
from app.core.errors import ApiError
from app.core.http import CurrentScope, DbConn, IfMatch, etag, router, stale
from app.core.jobs import BATCH_PRIORITY, INTERACTIVE_PRIORITY, RESUMABLE_PAUSES
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_job, missing, parser_calls, parsing, paths, received_date, repo, wiring
from app.features.pipeline.page_states_routes import page_states_router
from app.features.pipeline.schemas import (
    Appended,
    AppendRecords,
    BundleSummary,
    BundleVersion,
    BundleVersions,
    Document,
    DuplicatePage,
    DuplicateReview,
    Duplicates,
    DuplicateSetAside,
    Exhibit,
    Exhibits,
    ForeignPage,
    JobQueued,
    MissingItem,
    MissingItemChange,
    MissingItems,
    NoFacts,
    OpenedRequest,
    PageReplacement,
    PageShortfall,
    Processing,
    ProcessingCancelled,
    ProcessingJob,
    ProcessingRetried,
    ProvenanceChange,
    QuarantineAsk,
    QuarantinePage,
    ReplaceAsk,
    RequestDraft,
    RequestDraftAsk,
    RequestExtension,
    RequestLogged,
    RequestSent,
    RetryProgress,
    SortedPage,
    SortedPages,
    SortUnderWay,
    SourceCount,
    Split,
    SplitAsk,
)
from app.features.pipeline.service import (
    COMPARE_COPIES,
    RECONCILE_REVIEW,
    REPAIR_FACT_DATES,
    REPROCESS_CASE,
    SCAN_DOCUMENT,
)
from app.features.pipeline.together import together

log = logging.getLogger(__name__)

pipeline_router = router(prefix="/v1/cases", tags=["pipeline"])
pipeline_router.include_router(page_states_router)

_REVIEW = {"confirm": ("confirmed", "page.duplicate_confirmed"), "undo": ("kept", "page.duplicate_undone")}


def _quarantine(q: repo.Quarantine, job_id: uuid.UUID | None = None) -> QuarantinePage:
    return QuarantinePage(page_id=q.page_id, page_no=q.page_no, status=q.status, reason=q.reason, job_id=job_id)  # type: ignore[arg-type]


def _not_found() -> ApiError:
    return ApiError("not_found", "Not found.", 404)


def _forbidden() -> ApiError:
    return ApiError("forbidden", "You cannot do that on this case.", 403)


_GUARD_REFUSAL = "only the named expert confirms a copy"  # the message of 0166's guard


def _refused(error: InsufficientPrivilege) -> NoReturn:
    """The database refused a copy review. Its own check of who confirms (0166) is "you cannot do that"; anything
    else (a missing grant, a broken policy) is a fault and stays one, with its code and no words in the log."""
    if error.diag.message_primary == _GUARD_REFUSAL:
        raise _forbidden() from None
    log.error("copy review refused by the database: sqlstate %s", error.sqlstate)
    raise error


def _page(copy: repo.Copy) -> DuplicatePage:
    return DuplicatePage(
        page_id=copy.page_id,
        page_no=copy.page_no,
        copy_of_page_id=copy.copy_of_page_id,
        copy_of_page_no=copy.copy_of_page_no,
        status=copy.status,  # type: ignore[arg-type]
        version=copy.version,
    )


@pipeline_router.get("/{case_id}/duplicates", response_model=Duplicates)
async def list_duplicates(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
) -> Duplicates:
    return Duplicates(duplicates=[_page(c) for c in await repo.copies(conn, case_id)])


@pipeline_router.patch("/{case_id}/pages/{page_id}/duplicate", response_model=DuplicatePage)
async def review_duplicate(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.review_duplicate"))],
    version: IfMatch,
    body: DuplicateReview,
    conn: DbConn,
    scope: CurrentScope,
    response: Response,
) -> DuplicatePage:
    """Keep the copy set aside, or bring the page back. Confirming takes the page out of what is read and cited,
    so it is the named expert's alone (permissions.md)."""
    if body.action == "confirm" and not _confirms_copies(access):
        raise _forbidden()
    current = await repo.copy_review(conn, case_id, page_id)
    if current is None:
        raise _not_found()
    if current.version != version:
        raise stale()
    if current.copy_of_page_id is None or current.status not in ("suggested", "confirmed"):
        raise ApiError("conflict", "This page is not set aside as a copy.", 409)
    status, action = _REVIEW[body.action]
    try:
        moved = await repo.review_copy(conn, page_id, status, scope.person_id, version)
    except InsufficientPrivilege as error:
        _refused(error)
    if moved is None:
        raise stale()
    await audit.record(conn, action=action, target=f"page:{page_id}", case_id=case_id)
    if (status == "confirmed") != (current.status == "confirmed"):  # a suggested copy is counted like any other page
        await focus_job.queue_scoring_with(conn, case_id)
    if status == "kept" and pipeline_progressive_ready():  # a copy was never sent to a model: extract it now
        await wiring.registry().enqueue(conn, case_id, PROCESS_PAGES)
    after = await repo.copy_review(conn, case_id, page_id)
    assert after is not None
    response.headers["etag"] = etag(moved)
    return _page(after)


@pipeline_router.put("/{case_id}/pages/{page_id}/duplicate", response_model=DuplicatePage)
async def set_aside_page(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.review_duplicate"))],
    body: DuplicateSetAside,
    conn: DbConn,
    scope: CurrentScope,
    response: Response,
) -> DuplicatePage:
    """Set a page aside as a copy of another; the named expert confirms, an assistant only suggests."""
    page = await repo.copy_review(conn, case_id, page_id)
    original_id = await repo.page_id_of(conn, case_id, body.copy_of_page_no)
    if page is None or original_id is None:
        raise _not_found()
    if original_id == page_id:
        raise ApiError("invalid", "A page cannot be a copy of itself.", 422)
    if (await repo.copy_review(conn, case_id, original_id) or page).copy_of_page_id is not None:
        raise ApiError("conflict", "That page is itself a copy.", 409)
    decided = _confirms_copies(access)
    try:
        moved = await repo.set_aside_as_copy(
            conn, page_id, original_id, "confirmed" if decided else "suggested", scope.person_id
        )
    except InsufficientPrivilege as error:
        _refused(error)
    if moved is None:
        raise _not_found()
    await audit.record(
        conn,
        action="page.duplicate_set_aside" if decided else "page.duplicate_suggested",
        target=f"page:{page_id}",
        case_id=case_id,
    )
    if decided or page.status == "confirmed":  # a copy that is only suggested is counted like any other page
        await focus_job.queue_scoring_with(conn, case_id)
    after = await repo.copy_review(conn, case_id, page_id)
    assert after is not None
    response.headers["etag"] = etag(moved)
    return _page(after)


def _confirms_copies(access: CaseAccess) -> bool:
    return "page.confirm_duplicate" in access.allowed_actions


@pipeline_router.get("/{case_id}/pages/{page_no}/thumbnail", response_class=Response)
async def page_thumbnail(
    case_id: uuid.UUID,
    page_no: int,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    request: Request,
    conn: DbConn,
) -> Response:
    storage: CaseFileStorage | None = getattr(request.app.state, "storage", None)
    crypto: CaseCrypto | None = getattr(request.app.state, "crypto", None)
    if storage is None or crypto is None:
        raise ApiError("unavailable", "File storage is not ready.", 503)
    page_id = await repo.page_id_of(conn, case_id, page_no)
    if page_id is None:
        raise _not_found()
    path = paths.thumbnail_path(case_id, page_id)
    picture = await crypto.decrypt(conn, case_id, await storage.get(path), purpose=path)
    return Response(picture, media_type="image/jpeg", headers={"cache-control": "private, no-store"})


_MISSING_AUDIT = {
    "open": "missing_item.reopened",
    "not_available": "missing_item.not_available",
    "received": "missing_item.received",
}


def _crypto(request: Request) -> CaseCrypto:
    crypto: CaseCrypto | None = getattr(request.app.state, "crypto", None)
    if crypto is None:
        raise ApiError("unavailable", "File storage is not ready.", 503)
    return crypto


async def _missing_item(conn: DbConn, crypto: CaseCrypto, case_id: uuid.UUID, item: repo.MissingItem) -> MissingItem:
    description = await crypto.decrypt(
        conn, case_id, item.description, purpose=paths.missing_description_purpose(item.id)
    )
    reason = None
    if item.reason is not None:
        reason = (
            await crypto.decrypt(conn, case_id, item.reason, purpose=paths.missing_reason_purpose(item.id))
        ).decode()
    return MissingItem(
        id=item.id,
        citing_page_id=item.citing_page_id,
        citing_page_no=item.citing_page_no,
        word_ids=item.word_ids,
        description=description.decode(),
        reference_date=item.reference_date,
        status=item.status,  # type: ignore[arg-type]
        reason=reason,
        received_page_id=item.received_page_id,
        received_page_no=item.received_page_no,
        version=item.version,
    )


STILL_MISSING = ("open", "requested")


@pipeline_router.get("/{case_id}/missing-items", response_model=MissingItems)
async def list_missing_items(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    request: Request,
    conn: DbConn,
    response: Response,
) -> MissingItems:
    crypto = _crypto(request)
    items = [await _missing_item(conn, crypto, case_id, i) for i in await repo.missing_items(conn, case_id)]
    response.headers["cache-control"] = "private, no-store"
    still = [i for i in items if i.status in STILL_MISSING]
    shortfalls = [PageShortfall(**s) for s in await repo.page_shortfalls(conn, case_id)]
    return MissingItems(
        missing_items=items, still_missing=still, still_missing_count=len(still), page_shortfalls=shortfalls
    )


@pipeline_router.patch("/{case_id}/missing-items/{item_id}", response_model=MissingItem)
async def change_missing_item(
    case_id: uuid.UUID,
    item_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("request.draft"))],
    version: IfMatch,
    body: MissingItemChange,
    request: Request,
    conn: DbConn,
    scope: CurrentScope,
    response: Response,
) -> MissingItem:
    crypto = _crypto(request)
    current = await repo.missing_item(conn, case_id, item_id)
    if current is None:
        raise _not_found()
    if current.version != version:
        raise stale()
    if body.status not in missing.NEXT[current.status]:
        raise ApiError("conflict", "This item cannot change that way.", 409)
    reason: bytes | None = None
    received: uuid.UUID | None = None
    if body.status == "not_available":
        given = (body.reason or "").strip()
        if not given:
            raise ApiError("invalid", "Say why the document is not available.", 422)
        reason = await crypto.encrypt(conn, case_id, given.encode(), purpose=paths.missing_reason_purpose(item_id))
    if body.status == "received":
        if body.page_id is None:
            raise ApiError("invalid", "Choose the page that holds the document.", 422)
        if not await repo.page_added_after(conn, case_id, body.page_id, current.created_at):
            raise ApiError("conflict", "That page was not added after the item was listed.", 409)
        received = body.page_id
    moved = await repo.change_missing(
        conn,
        item_id,
        status=body.status,
        reason=reason,
        received_page_id=received,
        person_id=scope.person_id,
        version=version,
    )
    if moved is None:
        raise stale()
    await audit.record(conn, action=_MISSING_AUDIT[body.status], target=f"missing_item:{item_id}", case_id=case_id)
    after = await repo.missing_item(conn, case_id, item_id)
    assert after is not None
    response.headers["etag"] = etag(moved)
    response.headers["cache-control"] = "private, no-store"
    return await _missing_item(conn, crypto, case_id, after)


def _document(d: repo.DocumentRow) -> Document:
    out = Document(
        id=d.id,
        kind=d.kind,
        filename=d.filename,
        pages=d.pages,
        first_page_no=d.first_page_no,
        last_page_no=d.last_page_no,
        received_on=d.received_on,
        obtained_how=d.obtained_how,
        bundle_version=d.bundle_version,
    )
    if d.media_type is not None:  # known once the file has been sniffed (when it is cut into pages)
        out["media_type"] = d.media_type
        out["part_of"] = d.part_of
    if d.unreadable_reason is not None:
        out["unreadable_reason"] = d.unreadable_reason
    return out


def _exhibit(e: repo.ExhibitRow) -> Exhibit:
    return Exhibit(
        id=e.id,
        document_id=e.document_id,
        filename=e.filename,
        media_type=e.media_type,
        size=e.size,
        part_of=e.part_of,
        added_at=e.created_at,
    )


async def _foreign(conn: DbConn, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int, str]]:
    """Pages not in the pack's language; the packs are read only when a page has a language."""
    if not await repo.has_page_languages(conn, case_id):
        return []
    spoken = wiring.current().packs.for_case(await repo.case_codes(conn, case_id)).language
    return await repo.foreign_pages(conn, case_id, spoken)


@pipeline_router.get("/{case_id}/bundle/sorted", response_model=SortedPages)
async def bundle_sorted(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
    response: Response,
) -> SortedPages:
    pack = wiring.current().packs.for_case(await repo.case_codes(conn, case_id))
    order = {s["key"]: i for i, s in enumerate(pack.source_types())}
    rows = await repo.sorted_pages(conn, case_id)
    rows.sort(key=lambda r: (order.get(r[2], len(order)) if r[2] else len(order) + 1, r[3] is None, r[3] or 0, r[1]))
    response.headers["cache-control"] = "private, no-store"
    return SortedPages(
        pages=[
            SortedPage(
                page_id=r[0],
                page_no=r[1],
                source_type=r[2],
                source_type_status="suggested" if r[2] else None,
                date=r[3],
            )
            for r in rows
        ]
    )


def _retry_progress(found: repo.RetryProgress | None) -> RetryProgress | None:
    return None if found is None else RetryProgress(**vars(found))


@pipeline_router.get("/{case_id}/bundle/summary", response_model=BundleSummary)
async def bundle_summary(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
    response: Response,
) -> BundleSummary:
    async with together(conn) as reads:  # none needs another's answer: one wait for them all, not one each
        sources_read = reads.ask(repo.source_counts(conn, case_id))
        counts_read = reads.ask(repo.summary_counts(conn, case_id))
        docs_read = reads.ask(repo.documents(conn, case_id))
        held_read = reads.ask(repo.quarantines(conn, case_id))
        foreign_read = reads.ask(_foreign(conn, case_id))
        failed_read = reads.ask(record_entries.retryable_unread_pages(conn, case_id))
        no_facts_read = reads.ask(repo.no_fact_pages(conn, case_id))
        straightened_read = reads.ask(repo.straightened_count(conn, case_id))
        exhibits_read = reads.ask(repo.exhibits(conn, case_id))
        splits_read = reads.ask(repo.split_count(conn, case_id))
        retry_read = reads.ask(repo.retry_progress(conn, case_id, cost_guard()))
        unread_read = reads.ask(repo.unread_page_numbers(conn, case_id))
        copies_unread_read = reads.ask(repo.unread_copy_count(conn, case_id))
        processing_read = reads.ask(_processing_open(conn, case_id))
    sources, docs, held, failed = sources_read.result(), docs_read.result(), held_read.result(), failed_read.result()
    copies, unreadable, gaps, open_items = counts_read.result()
    unlisted_failed, unlisted_empty = no_facts_read.result()
    response.headers["cache-control"] = "private, no-store"
    suggested = [_quarantine(q) for q in held if q.status == "suggested"]
    set_aside = [_quarantine(q) for q in held if q.status in ("confirmed", "purged")]
    unopened = [_document(d) for d in docs if d.unreadable_reason]
    unlisted = sorted(unlisted_failed + unlisted_empty)
    return BundleSummary(
        pages=sum(n for _, n, _ in sources),
        by_source=[SourceCount(source_type=k, pages=n, first_page_no=first) for k, n, first in sources],
        duplicates=copies,
        unreadable=unreadable,
        straightened=straightened_read.result(),
        gaps=gaps,
        missing_items=open_items,
        documents=[_document(d) for d in docs],
        versions=[BundleVersion(**v) for v in repo.versions_of(docs)],
        quarantine_suggestions=suggested,
        quarantined=set_aside,
        unopened_documents=unopened,
        unopened_count=len(unopened),
        quarantine_listed=[*suggested, *set_aside],
        quarantine_confirmed=[q for q in set_aside if q.status == "confirmed"],
        suggested_count=len(suggested),
        set_aside_count=len(set_aside),
        exhibits=[_exhibit(e) for e in exhibits_read.result()],
        foreign_language=[ForeignPage(page_id=p, page_no=n, language=code) for p, n, code in foreign_read.result()],
        splits=splits_read.result(),
        failed_pages=failed,
        retrying=failed > 0 and await record_entries.entries_status(conn, case_id) == "preparing",
        retry=_retry_progress(retry_read.result()),
        unread_pages=unread_read.result(),
        unread_copies=copies_unread_read.result(),
        processing=processing_read.result(),
        no_facts=NoFacts(count=len(unlisted), pages=unlisted, failed_pages=unlisted_failed, empty_pages=unlisted_empty),
    )


async def _processing_open(conn: DbConn, case_id: uuid.UUID) -> bool:
    job = await repo.latest_processing(conn, case_id, (SCAN_DOCUMENT, PROCESS_BUNDLE, PROCESS_PAGES, REPROCESS_CASE))
    if job is None:
        return False
    return job["status"] in ("queued", "running") or (
        job["status"] == "paused" and job["error_code"] in RESUMABLE_PAUSES
    )


@pipeline_router.get("/{case_id}/exhibits", response_model=Exhibits)
async def list_exhibits(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
    response: Response,
) -> Exhibits:
    """Audio, video and imaging files: kept and listed, never paged or read (F36)."""
    response.headers["cache-control"] = "private, no-store"
    return Exhibits(exhibits=[_exhibit(e) for e in await repo.exhibits(conn, case_id)])


@pipeline_router.get("/{case_id}/bundle/versions", response_model=BundleVersions)
async def bundle_versions(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
) -> BundleVersions:
    return BundleVersions(versions=[BundleVersion(**v) for v in repo.versions_of(await repo.documents(conn, case_id))])


@pipeline_router.patch("/{case_id}/documents/{document_id}", response_model=Document)
async def change_provenance(
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    body: ProvenanceChange,
    conn: DbConn,
    response: Response,
) -> Document:
    if await repo.document(conn, case_id, document_id) is None:
        raise _not_found()
    changes = body.model_dump(exclude_unset=True)
    if body.received_on is not None:
        zone = wiring.current().packs.for_case(await repo.case_codes(conn, case_id)).timezone
        if received_date.in_future(body.received_on, zone, dt.datetime.now(dt.UTC)):
            raise ApiError("invalid", "The date received is in the future.", 422, field="received_on")
    if changes:
        await repo.change_provenance(conn, document_id, changes)
        await audit.record(
            conn, action="document.provenance_changed", target=f"document:{document_id}", case_id=case_id
        )
    after = await repo.document(conn, case_id, document_id)
    assert after is not None
    response.headers["cache-control"] = "private, no-store"
    return _document(after)


@pipeline_router.delete("/{case_id}/documents/{document_id}", status_code=204)
async def delete_document(
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    request: Request,
    conn: DbConn,
) -> None:
    # Always 404 today: `app_api` has no DELETE policy on `app.documents`. Whoever adds one must queue the sort after
    # the audit row (`focus_job.queue_scoring_with`) when a page of another document was replaced by one of this one.
    if await repo.document(conn, case_id, document_id) is None:
        raise _not_found()
    storage_path, page_ids = await repo.document_storage_paths(conn, case_id, document_id)
    if not await repo.delete_document(conn, case_id, document_id):
        raise _not_found()
    await audit.record(conn, action="document.deleted", target=f"document:{document_id}", case_id=case_id)
    storage: CaseFileStorage | None = getattr(request.app.state, "storage", None)
    if storage is not None:
        to_remove: list[str] = []
        if storage_path:
            to_remove.extend(await storage.list_recursive(storage_path))
        for page_id in page_ids:
            to_remove.extend(await storage.list_recursive(paths.page_prefix(case_id, page_id)))
        if to_remove:
            await storage.delete(to_remove)


@pipeline_router.post("/{case_id}/documents/append", status_code=202, response_model=Appended)
async def append_records(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    body: AppendRecords,
    conn: DbConn,
) -> Appended:
    ids = sorted(set(body.document_ids))
    found, split = await repo.appendable(conn, case_id, ids)
    if found != len(ids):
        raise _not_found()
    if split:
        raise ApiError("conflict", "These records are already in the bundle.", 409)
    version = await repo.group_version(conn, case_id, ids)
    job_id = await wiring.registry().enqueue(conn, case_id, PROCESS_PAGES)
    await audit.record(conn, action="bundle.appended", target=f"case:{case_id}", case_id=case_id)
    return Appended(job_id=job_id, bundle_version=version)


@pipeline_router.post("/{case_id}/instructing-party-requests/draft", response_model=RequestDraft)
async def draft_request(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("request.draft"))],
    body: RequestDraftAsk,
    request: Request,
    conn: DbConn,
    response: Response,
) -> RequestDraft:
    crypto = _crypto(request)
    services = wiring.current()
    pack = services.packs.for_case(await repo.case_codes(conn, case_id))
    who = await services.identity(conn, case_id)

    def strip(text: str) -> str:
        return pii.strip(text, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth).text

    async def clean(text: str) -> str:
        # Presidio is CPU work: on a worker thread, so the loop keeps answering other requests.
        return await asyncio.to_thread(strip, text)

    items = await repo.open_missing(conn, case_id)
    lines = []
    for item in items:
        words = await crypto.decrypt(
            conn, case_id, item.description, purpose=paths.missing_description_purpose(item.id)
        )
        lines.append(f"- {await clean(words.decode())} ({pack.page_reference(item.citing_page_no)})")
    unreadable = await repo.clearer_copy_pages(conn, case_id)
    unopened = await repo.unopened_documents(conn, case_id)
    foreign = await repo.foreign_pages(conn, case_id, pack.language)
    # Their own reference and name, never the case's private label (screen 08b). Two parties instructing
    # together are greeted by the pack's word for them.
    parties = await instructing_party_contacts(conn, case_id)
    reference = next((p.reference.strip() for p in parties if p.reference and p.reference.strip()), "")
    greeting = {"greeting": await clean(parties[0].name)} if len(parties) == 1 else {}
    wording = missing.request_wording(
        pack,
        case_reference=await clean(reference) if reference else "",
        missing_lines=lines,
        copy_lines=[
            *(f"- {pack.page_reference(n)}" for _, n in unreadable),
            *[f"- {await clean(f)}" for _, f in unopened],
        ],
        expert_name=await repo.named_expert_name(conn, case_id),
        **greeting,
    )
    if not reference:
        wording = _without_reference(wording)
    notes = []
    set_aside = [q.page_no for q in await repo.quarantines(conn, case_id) if q.status == "confirmed"]
    if set_aside:
        notes.append(pack.quarantine_note(pages=", ".join(str(n) for n in set_aside)))
    if foreign:
        notes.append(pack.translation_request(pages=", ".join(str(n) for _, n, _ in foreign)))
    days = pack.request_extension_days()
    due = await repo.case_due_date(conn, case_id)
    extension = None
    today = dt.datetime.now(ZoneInfo(pack.timezone)).date()
    nothing_to_ask = not (lines or unreadable or unopened or foreign or set_aside)
    if days is not None and due is not None and due >= today:  # an overdue report has no date left to protect
        after = max(due - dt.timedelta(days=days), today)
        extension = RequestExtension(days=days, due_date=due, after_date=after)
        if body.extension:
            notes.append(pack.extension_request(days=str(days)))
    # The notes sit just before the template's last paragraph (its sign-off).
    head, _, sign_off = wording["body"].rpartition("\n\n")
    text = "\n\n".join([head, *notes, sign_off]) if notes and head else wording["body"]
    response.headers["cache-control"] = "private, no-store"
    kept = await repo.opened_request(conn, case_id)
    opened = None
    if kept is not None:
        plain = await crypto.decrypt(conn, case_id, kept, purpose=paths.opened_request_purpose(case_id))
        opened = OpenedRequest.model_validate_json(plain)
    return RequestDraft(
        label=wording["label"],
        subject=await clean(wording["subject"]),
        body=await clean(text),
        missing_item_ids=[i.id for i in items],
        clearer_copy_page_ids=[p for p, _ in unreadable],
        clearer_copy_page_nos=[n for _, n in unreadable],
        unreadable_document_ids=[i for i, _ in unopened],
        unreadable_document_names=[await clean(f) for _, f in unopened],
        translation_page_ids=[p for p, _, _ in foreign],
        translation_page_nos=[n for _, n, _ in foreign],
        extension=extension,
        nothing_to_ask=nothing_to_ask,
        opened=opened,
    )


def _without_reference(wording: dict[str, str]) -> dict[str, str]:
    """Tidies the gap the pack's template leaves when they have given no reference: empty brackets,
    doubled spaces and a subject ending in its separator."""
    tidied = {k: re.sub(r"(?<=\S) {2,}", " ", re.sub(r" ?\(\)", "", v)) for k, v in wording.items()}
    tidied["subject"] = tidied["subject"].rstrip(" :-")
    return tidied


def _mailto(to: str | None, subject: str, body: str) -> str:
    """An RFC 6068 link: the address, then the subject and text percent-encoded."""
    return f"mailto:{quote(to or '', safe='@')}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"


@pipeline_router.post("/{case_id}/instructing-party-requests", status_code=201, response_model=RequestLogged)
async def log_request(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("request.draft"))],
    body: RequestSent,
    request: Request,
    conn: DbConn,
    scope: CurrentScope,
    response: Response,
) -> RequestLogged:
    crypto = _crypto(request)
    items = sorted(set(body.missing_item_ids))
    pages = list(dict.fromkeys(body.clearer_copy_page_ids))
    if await repo.count_known(conn, "missing_items", case_id, items) != len(items):
        raise _not_found()
    if await repo.count_known(conn, "pages", case_id, pages) != len(pages):
        raise _not_found()
    told = list(dict.fromkeys(body.quarantined_page_ids))
    if await repo.count_quarantined(conn, case_id, told) != len(told):
        raise _not_found()
    response.headers["cache-control"] = "private, no-store"
    if not body.sent:  # the expert's email was only opened: nothing is recorded as sent (N-014)
        kept = OpenedRequest.model_validate(body.model_dump())
        sealed = await crypto.encrypt(
            conn, case_id, kept.model_dump_json().encode(), purpose=paths.opened_request_purpose(case_id)
        )
        await repo.keep_opened_request(conn, case_id, sealed)
        await audit.record(
            conn, action="instructing_party_request.draft_opened", target=f"case:{case_id}", case_id=case_id
        )
        return RequestLogged(id=None, mailto=_mailto(body.to, body.subject, body.body))
    request_id = uuid.uuid4()
    subject = await crypto.encrypt(
        conn, case_id, body.subject.encode(), purpose=paths.request_subject_purpose(request_id)
    )
    text = await crypto.encrypt(conn, case_id, body.body.encode(), purpose=paths.request_body_purpose(request_id))
    await repo.log_request(
        conn,
        case_id,
        request_id=request_id,
        missing_item_ids=items,
        page_ids=pages,
        subject=subject,
        body=text,
        follow_up_on=body.follow_up_on,
        person_id=scope.person_id,
        quarantined_page_ids=told,
    )
    await repo.mark_requested(conn, case_id, items, scope.person_id)
    await repo.forget_opened_request(conn, case_id)
    await audit.record(
        conn,
        action="instructing_party_request.logged",
        target=f"instructing_party_request:{request_id}",
        case_id=case_id,
    )
    return RequestLogged(id=request_id, mailto=_mailto(body.to, body.subject, body.body))


async def _followed_job(conn: DbConn, case_id: uuid.UUID) -> dict[str, object] | None:
    """The job screen 07 shows, and so the one its buttons speak of: the latest bundle job, or, once that is done,
    a compare or reconcile that stopped and left the case unreconciled (the sweep does not queue it twice)."""
    row = await repo.latest_processing(conn, case_id, (SCAN_DOCUMENT, PROCESS_BUNDLE, PROCESS_PAGES, REPROCESS_CASE))
    if row is None or row["status"] == "done":
        stopped = await repo.stopped_reconcile(conn, case_id, (COMPARE_COPIES, RECONCILE_REVIEW))
        if stopped is not None and not await ledger_state(conn, case_id):
            return stopped
    return row


@pipeline_router.get("/{case_id}/process", response_model=Processing)
async def processing(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.view_metadata"))],
    conn: DbConn,
) -> Processing:
    """The latest processing job, so screen 07 can follow it after an upload (architecture 5.3). An upload
    is scanned first and the scan queues the bundle job, so the screen follows the newest until it ends. `sort` says
    since when the records are being sorted for the focused review, for the screens that wait for it."""
    row = await _followed_job(conn, case_id)
    sort = await repo.sort_under_way(conn, case_id)
    return Processing(
        job=None if row is None else ProcessingJob(**row),  # type: ignore[arg-type]
        sort=None if sort is None else SortUnderWay(queued_at=sort[0], started_at=sort[1]),
    )


@pipeline_router.post("/{case_id}/process", status_code=202, response_model=JobQueued)
async def start_processing(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    conn: DbConn,
) -> JobQueued:
    """Processes whatever is not done yet: finished pages are never read again. A bundle job already queued,
    running or paused to resume is returned instead of queueing another (BG-08). A case with no records file is
    refused, and a draft moves to `processing` (state-machines.md, Case)."""
    if not await repo.has_records_file(conn, case_id):
        raise ApiError("invalid", "Add the records before preparing the bundle.", 422, fields=["records"])
    await repo.begin_processing(conn, case_id)
    live = await repo.live_bundle_job(conn, case_id, sorted(RESUMABLE_PAUSES))
    if live is not None:
        return JobQueued(job_id=live)
    return JobQueued(job_id=await wiring.registry().enqueue(conn, case_id, PROCESS_BUNDLE))


@pipeline_router.post("/{case_id}/process/cancel", status_code=202, response_model=ProcessingCancelled)
async def cancel_processing(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    scope: CurrentScope,
    conn: DbConn,
) -> ProcessingCancelled:
    """Stops processing at the next page boundary; pages being read finish and are kept."""
    cancelled = await repo.request_cancel(conn, case_id, scope.person_id)
    if cancelled:
        await audit.record(conn, action="bundle.processing_cancelled", target=f"case:{case_id}", case_id=case_id)
    return ProcessingCancelled(cancelled=cancelled)


@pipeline_router.post("/{case_id}/process/retry", response_model=ProcessingRetried, response_model_exclude_none=True)
async def retry_processing(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    conn: DbConn,
) -> ProcessingRetried:
    """Try again: puts the case's failed processing jobs back on the queue (failed to queued). Finished
    pages are never read again. Nothing failed is not an error: the answer is a count of 0. When the job screen 07
    shows is a stopped compare or reconcile, only that job goes back, and when that job is done, none does: an older
    failed one the screen never showed may read pages again and cost money."""
    registry = wiring.registry()
    kinds = (SCAN_DOCUMENT, PROCESS_BUNDLE, PROCESS_PAGES, REPROCESS_CASE, COMPARE_COPIES, RECONCILE_REVIEW)
    requeued = 0
    live = await repo.has_live_bundle_job(conn, case_id)
    blocked = False
    limited = False
    failed = await repo.failed_job_ids(conn, case_id, kinds)
    shown = await _followed_job(conn, case_id)
    if shown is not None and shown["status"] == "done":
        failed = []  # a second press, or a screen left open: the one job it was about is back on the queue, or done
    elif shown is not None and shown["kind"] in (COMPARE_COPIES, RECONCILE_REVIEW):
        failed = [(job_id, name) for job_id, name in failed if job_id == shown["id"]]
    for job_id, name in failed:
        kind = registry.kinds[name]
        if live and kind.changes_case:
            blocked = True  # the running job holds the case's lock: a job queued now could only wait
            continue
        priority = INTERACTIVE_PRIORITY if kind.interactive else BATCH_PRIORITY
        if await repo.requeue_failed(conn, job_id, registry.queue_for(name), priority, kind.changes_case):
            requeued += 1
        elif await repo.retry_limited(conn, job_id):
            limited = True  # put back 5 times already: support has to requeue it (BG-07)
    if limited and not requeued and not blocked:
        raise ApiError(
            "retry_limit", "This has been tried several times and keeps failing. Please contact support.", 409
        )
    if requeued:
        await audit.record(conn, action="bundle.processing_retried", target=f"case:{case_id}", case_id=case_id)
    return ProcessingRetried(requeued=requeued, blocked=True if blocked else None)


@pipeline_router.post("/{case_id}/reprocess", status_code=202, response_model=JobQueued)
async def reprocess(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    scope: CurrentScope,
    conn: DbConn,
) -> JobQueued:
    """The opt-in to read every page again with the cell's current model; verified facts never change."""
    await repo.opt_in_reprocess(conn, case_id, scope.person_id)
    job_id = await wiring.registry().enqueue(conn, case_id, REPROCESS_CASE)
    await audit.record(conn, action="bundle.reprocess_requested", target=f"case:{case_id}", case_id=case_id)
    return JobQueued(job_id=job_id)


@pipeline_router.post("/{case_id}/repair-fact-dates", status_code=202, response_model=JobQueued)
async def repair_fact_dates_route(
    case_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("case.upload"))],
    conn: DbConn,
) -> JobQueued:
    """Reads dates again from the printed words on each page, without guessing from free text: fills missing dates,
    and marks to check (or takes back, when the page does not print it) the date of a suggestion nobody has checked."""
    job_id = await wiring.registry().enqueue(conn, case_id, REPAIR_FACT_DATES)
    await audit.record(conn, action="bundle.repair_fact_dates_requested", target=f"case:{case_id}", case_id=case_id)
    return JobQueued(job_id=job_id)


def _decides(access: CaseAccess) -> bool:
    """Only the named expert confirms, dismisses or undoes a quarantine (permissions.md)."""
    return "fact.verify" in access.allowed_actions


@pipeline_router.post("/{case_id}/pages/{page_id}/quarantine", response_model=QuarantinePage)
async def quarantine_page(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.quarantine"))],
    body: QuarantineAsk,
    scope: CurrentScope,
    conn: DbConn,
) -> QuarantinePage:
    """An assistant's call suggests; the named expert's confirms (accepting any suggestion)."""
    if await repo.page_no_of(conn, case_id, page_id) is None:
        raise _not_found()
    await repo.lock_page(conn, page_id)
    live = await repo.live_quarantine(conn, case_id, page_id)
    if live is None:
        live = await repo.suggest_quarantine(conn, case_id, page_id, body.reason, scope.person_id)
        await audit.record(conn, action="page.quarantine_suggested", target=f"page:{page_id}", case_id=case_id)
    if not _decides(access) or live.status == "confirmed":
        return _quarantine(live)
    await repo.confirm_quarantine(conn, live, body.reason, scope.person_id)
    await audit.record(conn, action="page.quarantined", target=f"page:{page_id}", case_id=case_id)
    await focus_job.queue_scoring_with(conn, case_id)
    return QuarantinePage(page_id=page_id, page_no=live.page_no, status="confirmed", reason=body.reason)


@pipeline_router.delete("/{case_id}/pages/{page_id}/quarantine", response_model=QuarantinePage)
async def release_page(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.quarantine"))],
    scope: CurrentScope,
    conn: DbConn,
) -> QuarantinePage:
    if not _decides(access):
        raise ApiError("forbidden", "You cannot do that on this case.", 403)
    if await repo.page_no_of(conn, case_id, page_id) is not None:
        await repo.lock_page(conn, page_id)
    live = await repo.live_quarantine(conn, case_id, page_id)
    if live is None:
        if await repo.was_purged(conn, case_id, page_id):
            raise ApiError("conflict", "This page's image and text have been deleted, so it cannot be put back.", 409)
        raise _not_found()
    status = await repo.close_quarantine(conn, live, scope.person_id)
    job_id = None
    if status == "undone":
        job_id = await wiring.registry().enqueue(conn, case_id, PROCESS_PAGES)
        await audit.record(conn, action="page.quarantine_undone", target=f"page:{page_id}", case_id=case_id)
        await focus_job.queue_scoring_with(conn, case_id)  # after the reading, so that it sorts what was read
    else:
        await audit.record(conn, action="page.quarantine_dismissed", target=f"page:{page_id}", case_id=case_id)
    return QuarantinePage(page_id=page_id, page_no=live.page_no, status=status, reason=live.reason, job_id=job_id)  # type: ignore[arg-type]


@pipeline_router.post("/{case_id}/pages/{page_id}/replace", response_model=PageReplacement)
async def replace_page(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.replace"))],
    body: ReplaceAsk,
    scope: CurrentScope,
    conn: DbConn,
) -> PageReplacement:
    """A clearer copy (uploaded as later records) replaces the page. Its first page supersedes the
    old one once it has been cut into pages; the old page keeps its number, stays readable and keeps
    its facts."""
    if await repo.page_no_of(conn, case_id, page_id) is None:
        raise _not_found()
    if not await repo.document_in_case(conn, case_id, body.document_id):
        raise _not_found()
    await repo.lock_replacements(conn, case_id)
    if await repo.replacement_taken(conn, page_id, body.document_id):
        raise ApiError("conflict", "That page or copy has already been used for a clearer copy.", 409)
    if await repo.replacement_loops(conn, case_id, page_id, body.document_id):
        message = "A page cannot be replaced by itself, by a page it has replaced, or by the scan it was cut from."
        raise ApiError("conflict", message, 409)
    await repo.ask_replacement(conn, case_id, page_id, body.document_id, scope.person_id)
    new_page_id, new_page_no = (await repo.link_replacements(conn, case_id)).get(page_id, (None, None))
    await audit.record(conn, action="page.replaced", target=f"page:{page_id}", case_id=case_id)
    if new_page_id is not None:  # else the job that cuts the copy into pages links it and queues the sort
        await focus_job.queue_scoring_with(conn, case_id)
    return PageReplacement(
        page_id=page_id, document_id=body.document_id, new_page_id=new_page_id, new_page_no=new_page_no
    )


@pipeline_router.post("/{case_id}/pages/{page_id}/split", response_model=Split, status_code=202)
async def split_page(
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    access: Annotated[CaseAccess, Depends(require_case_access("page.replace"))],
    body: SplitAsk,
    request: Request,
    conn: DbConn,
) -> Split:
    """A two-page scan is cut in two. The halves are added as new pages after the last one (never
    renumbering); the original stays as it is, with its checked facts."""
    number = await repo.page_no_of(conn, case_id, page_id)
    if number is None:
        raise _not_found()
    if await repo.split_blocked(conn, page_id):
        raise ApiError("conflict", "That page has already been split or replaced.", 409)
    services = wiring.current()
    crypto = _crypto(request)
    path = paths.page_pdf_path(case_id, page_id)
    page_pdf = await crypto.decrypt(conn, case_id, await services.storage.get(path), purpose=path)
    try:
        # Runs in the API process, so the cut is a sandbox call: a hang or a dead parser fails this request only,
        # before anything is stored or queued (the sandbox starts itself on first use).
        cut = await sandbox.run(parsing.halves, page_pdf, body.axis, body.at, body.first)
    except sandbox.SandboxError as error:
        if not parser_calls.is_input_fault(error):  # no child could run it: say so, the page is not at fault
            raise ApiError("unavailable", "Page cutting is not ready. Try again in a moment.", 503) from error
        raise ApiError("invalid", "This page could not be cut in two.", 422) from error
    document_id = uuid.uuid4()
    prefix = paths.part_prefix(case_id, document_id)
    object_path = f"{prefix}/file"
    await services.storage.put(object_path, await crypto.encrypt(conn, case_id, cut, purpose=object_path))
    await repo.add_split_document(
        conn,
        case_id,
        page_id,
        document_id=document_id,
        filename=f"split-of-page-{number}.pdf",
        sha256=hashlib.sha256(cut).hexdigest(),
        storage_path=prefix,
    )
    job_id = await wiring.registry().enqueue(conn, case_id, SCAN_DOCUMENT)
    await audit.record(conn, action="page.split", target=f"page:{page_id}", case_id=case_id)
    return Split(page_id=page_id, document_id=document_id, job_id=job_id)
