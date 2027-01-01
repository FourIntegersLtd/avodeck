"""The bundle pipeline's jobs (architecture 7).

- `scan_document`: every document not yet scanned is scanned as it sits in Storage. An infected one
  is recorded and audited and never becomes pages; if a clean one is waiting, `process_bundle` is queued.
- `process_bundle` / `process_pages`: clean documents are cut into pages, numbered once after the
  case's last page in upload order, and each page's PDF, image and thumbnail are sealed and stored.
  Each page's words come from its text layer or OCR (T-07a); then each page is sent once to the
  model (T-07b) with identifiers stripped. Facts not found in their cited words are refused and the
  page is asked once more, then marked `needs_human`; facts citing crossed-out words are dropped.
  Each fact's date is the printed date the model points at, read by code in the pack's date order;
  one that is not printed in full is marked `please_check` and never guessed. Then each new page is
  compared with the case's pages (picture and word hashes, then word by word) and a copy is set
  aside pointing at the earliest page it copies; it keeps its number, pictures and facts (F13).
- `process_pages` with named pages (`queue_pages`) reads them again: new pictures in the page's
  `rotation`, words read again and turned with it. `extract_page_text` (`queue_page_text`) takes the
  page's words from the expert's typed-out text instead. A page read again keeps its number; its
  unchecked suggestions are superseded and it is extracted again; each checked fact moves onto the
  same words in the new reading, or is flagged "Please check" when they are gone.

Every step checks what already exists, so a retried or repeated job changes nothing. Job rows and
logs carry numbers and step codes only (rule 6).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import json
import logging
import os
import shutil
import tempfile
import time
import uuid
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import takewhile
from pathlib import Path
from typing import Any

import pikepdf
from psycopg import AsyncConnection

from app.core import audit, case_files, notifications, sandbox
from app.core.ai import embed, pii, provenance
from app.core.ai.answers import page_subject, reference_subject
from app.core.ai.bedrock import ServiceBusy
from app.core.ai.cell import model_for
from app.core.ai.kit import InvalidOutput, OutputTruncated, TooLargeForFallback
from app.core.ai.ocr import OcrFailed, OcrPage, OcrResult, record_call
from app.core.config import ConfigError, document_limits, pipeline_progressive_ready, sandbox_settings
from app.core.contracts import page_states
from app.core.contracts.fact_dates import latest_printed_date
from app.core.contracts.fact_flags import flag_for_recheck
from app.core.contracts.fact_verifications import log_remaps
from app.core.contracts.page_states import FailureReason
from app.core.contracts.pipeline import PROCESS_BUNDLE as PROCESS_BUNDLE
from app.core.contracts.pipeline import PROCESS_PAGES as PROCESS_PAGES
from app.core.contracts.pipeline import transcription_purpose
from app.core.contracts.record_entries import RETRY_UNREAD
from app.core.crypto import CaseCrypto
from app.core.db import job_checkouts
from app.core.errors import ProcessingPaused
from app.core.jobs import RESUMABLE_PAUSES, JobContext, JobParked, checkout_cap
from app.core.scan import ScanUnavailable
from app.core.storage import StorageError
from app.core.words_fingerprint import WordForFingerprint
from app.features.pipeline import batches as page_batches
from app.features.pipeline import (
    convert,
    coverage,
    date_repair,
    dates,
    duplicates,
    extract,
    fact_seal,  # noqa: F401  (registers seal_fact_values)
    focus_job,
    gaps,
    ingest,
    language,
    masked,
    missing,
    page_versions,
    parser_calls,
    parsing,
    paths,
    quarantine,
    repo,
    result_rows,
    review_reconcile,
    steplog,
)
from app.features.pipeline.asking import answer_group
from app.features.pipeline.batches import BatchRunClosed, BatchScope
from app.features.pipeline.render import Pictures
from app.features.pipeline.shared import (
    CONCURRENCY as CONCURRENCY,  # re-exported: other modules read it here
)
from app.features.pipeline.shared import (
    MAX_TIMED_OUT_CUTS,
    PART_OBJECT,
    Altered,
    Stop,
    cut_window,
    first_version,
    recut,
    seal_all,
    within_upload_budget,
)
from app.features.pipeline.shared import (
    bounded as bounded,
)
from app.features.pipeline.shared import stored_chunks as _chunks_free
from app.features.pipeline.straighten import quarter_turn
from app.features.pipeline.wiring import PipelineServices, current
from app.features.pipeline.wiring import registry as job_registry
from app.features.pipeline.words import assess, sanitised, turned, typed

SCAN_DOCUMENT = "scan_document"
REPROCESS_CASE = "reprocess_case"  # the expert's opt-in to extract every page again
RETRY_UNREAD_PAGES = RETRY_UNREAD  # extract again only the pages the model could not read
EXTRACT_ENTRIES = "extract_entries"  # read entries only, for a case extracted before entries existed (ADR 0028)
COMPARE_COPIES = "compare_copies"  # compare the pages a lost picture hash left out
RECONCILE_REVIEW = "reconcile_review"  # only reconciles, so it may run on a case on hold (migration 0185)
REPAIR_FACT_DATES = "repair_fact_dates"  # fill event_date from printed words when extraction left it null
READ_PAGE_BATCH = "read_page_batch"  # a page-batch child of a bundle job (ADR 0038); no case lock
PURGE_QUARANTINED = "purge_quarantined_pages"  # the daily deletion of quarantined pages' images and text
# How many pages run at once, by what the work waits on. No setting: a limit is a fact about the vendor
# or the machine, not a choice for whoever runs the cell.
OCR_CONCURRENCY = 30  # Azure S0 allows 15 submits/s; 30 pages in flight at ~5 s each is ~6 submits/s
STORAGE_CONCURRENCY = 20  # S3-only work (reading pictures back, writing page files): latency, not bandwidth
DB_CONCURRENCY = 6  # database-only work: each task holds a pooled connection, and the pool has to keep spare ones
CPU_CONCURRENCY = min(  # the cores this process may use (not the host's), at most 8
    8, len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2)
)
_CPU = ThreadPoolExecutor(max_workers=CPU_CONCURRENCY, thread_name_prefix="pipeline-cpu")  # JPEG and hash work
# One split at a time in this process (in each event loop: a semaphore belongs to the loop that first waits on it).
_SPLITS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
LIMITS = convert.limits_from(document_limits())  # page caps, image caps and the convert cap come from settings
log = logging.getLogger(__name__)

STEPS = ("split", "ocr", "sort", "duplicates", "missing")  # the steps the Preparing screen shows
READY = "bundle_ready"  # the notification kind sent when new pages are ready


async def _noop(conn: AsyncConnection) -> None:
    return None


async def _put_sealed(
    conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, path: str, data: bytes
) -> None:
    await services.storage.put(path, await services.crypto.encrypt(conn, case_id, data, purpose=path))


async def scan_document(ctx: JobContext) -> None:
    services = current()
    async with ctx.transaction() as conn:
        waiting = await repo.unscanned_documents(conn, ctx.case_id)
    # records files the one pass takes are scanned in the same pass that cuts them
    waiting = await ingest.leave_records(ctx, services, waiting, pipeline_progressive_ready())
    for doc in waiting:
        try:
            # One chunk at a time, each read from S3 with no connection and opened in its own short transaction;
            # the scanner itself is called with no connection held.
            result = await services.scanner.scan(_chunks_free(ctx, services, doc.storage_path))
        except ScanUnavailable:
            # Fail closed (F42): nothing is recorded, so the file is not accepted; the queue retries.
            log.warning("virus scanner unreachable; the document stays unscanned")
            raise
        async with ctx.transaction() as conn:
            added = await repo.record_scan(conn, ctx.case_id, doc.id, result.clean, result.signature)
            if added and not result.clean:
                await audit.record(conn, action="document.infected", target=f"document:{doc.id}", case_id=ctx.case_id)
    async with ctx.transaction() as conn:
        if await _needs_reading(conn, ctx.case_id, {doc.id for doc in waiting}):
            await services.registry.enqueue(conn, ctx.case_id, PROCESS_BUNDLE)
    await ctx.progress(100, step="scan")


async def _needs_reading(conn: AsyncConnection, case_id: uuid.UUID, scanned: set[uuid.UUID]) -> bool:
    """A letter scanned while records wait their turn must not queue them a second time (U-069). Records this run
    scanned are queued unless a read has yet to start; older unsplit ones only if nothing is queued or running."""
    unsplit = {doc.id for doc in await repo.clean_unsplit(conn, case_id)}
    if not unsplit:
        return False
    if unsplit & scanned:
        return not await repo.bundle_queued(conn, case_id)
    return not await repo.bundle_under_way(conn, case_id)


@contextlib.asynccontextmanager
async def _scratch(data: bytes | None = None) -> AsyncIterator[Path]:
    """A plaintext file in the private scratch directory (`0600` in a `0700` directory, DP-06), deleted when the
    block ends however it ends. Creating and deleting it are single system calls; the writing is done by the caller
    in a thread."""
    scratch = case_files.scratch_file(data)
    path = Path(scratch.__enter__())
    try:
        yield path
    finally:  # synchronous on purpose: it must run even while the task is being cancelled
        scratch.__exit__(None, None, None)


@contextlib.asynccontextmanager
async def _download(ctx: JobContext, services: PipelineServices, doc: repo.Document) -> AsyncIterator[Path]:
    """A stored document's bytes in a scratch file, written as the parts are read (one part in memory at a time).
    The bytes are checked against the SHA-256 and the part count the upload recorded before they are used
    (`Altered`, PV-07). The file is deleted when the block ends, however it ends."""
    async with _scratch() as path:
        digest, parts = hashlib.sha256(), 0
        with path.open("wb") as out:
            async for chunk in _chunks_free(ctx, services, doc.storage_path):  # S3 with no connection held
                parts += 1
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
        if (doc.sha256 is not None and not hmac.compare_digest(digest.hexdigest(), doc.sha256)) or (
            doc.parts is not None and parts != doc.parts
        ):
            raise Altered
        yield path


def _head(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(2048)  # all `convert.sniff` needs to tell a PDF apart


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


TooManyPages = parsing.TooManyPages


def _count_timeout(size: int) -> float | None:
    """The page count's timeout for a file of this size: the pool's own (`None`) for a small one, more for a big one."""
    base = sandbox_settings().timeout_seconds
    scaled = parser_calls.count_timeout(size, base)
    return scaled if scaled > base else None


def _checked_pages(source: Path | bytes) -> int:
    """The in-process form of `parsing.count_pages` with the cell's per-document cap (the split itself runs the
    count in a sandbox child, `_unpack`)."""
    return parsing.checked_pages(source, LIMITS.max_document_pages)


@contextlib.asynccontextmanager
async def _unpacked(path: Path, filename: str) -> AsyncIterator[parsing.UnpackedFiles]:
    """`parsing.unpack_file` of a scratch file: the child reads it by path and leaves the converted PDF and the
    members as files in a private directory beside it, which is removed when the block ends, however it ends."""
    async with _scratch() as probe:  # the private scratch directory is the probe file's parent
        out = Path(tempfile.mkdtemp(prefix="unpack-", dir=probe.parent))
        try:
            yield await parser_calls.run(parsing.unpack_file, str(path), filename, LIMITS, str(out))
        finally:
            shutil.rmtree(out, ignore_errors=True)


async def _unpack(
    conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, doc: repo.Document, path: Path
) -> int:
    """Counts one document's pages; the files inside an email or a zip become documents of their
    own (cut on the next round) and files that cannot be paged become exhibits (F36). A PDF is opened from
    its file and never held as one `bytes`; nothing else is sent to or read back from the child whole."""
    media = await asyncio.to_thread(convert.sniff_path, path)
    if media == convert.PDF:
        await repo.set_media_type(conn, doc.id, convert.PDF)
        count = await parser_calls.run(
            parsing.count_pages, str(path), LIMITS.max_document_pages, timeout=_count_timeout(path.stat().st_size)
        )
        # the page count the file itself states (PV-11), read in a child like every other call on a stranger's file
        await repo.set_pages_declared(conn, doc.id, await parser_calls.run(parsing.declared_pages, str(path)))
        return count
    size = path.stat().st_size
    digest = await asyncio.to_thread(_file_sha256, path)
    if media != convert.ZIP and size > LIMITS.max_convert_bytes:
        # Too big to read whole and convert: kept as it is, like any file we cannot turn into pages.
        return await _record_unpacked(
            conn, services, case_id, doc, parsing.UnpackedFiles(media, exhibit=True), size, digest
        )
    async with _unpacked(path, doc.filename) as found:
        return await _record_unpacked(conn, services, case_id, doc, found, size, digest)


async def _record_unpacked(
    conn: AsyncConnection,
    services: PipelineServices,
    case_id: uuid.UUID,
    doc: repo.Document,
    found: parsing.UnpackedFiles,
    size: int,
    digest: str,
) -> int:
    if found.members and await repo.part_depth(conn, doc.id) >= LIMITS.max_depth:
        found = parsing.UnpackedFiles(found.media_type, exhibit=True)
    if found.members and not await within_upload_budget(
        conn, LIMITS, doc.id, len(found.members), sum(m.size for m in found.members)
    ):
        found = parsing.UnpackedFiles(found.media_type, exhibit=True)  # kept whole, like a file over the limits
    for n, member in enumerate(found.members, start=1):
        child = uuid.uuid4()
        prefix = paths.part_prefix(case_id, child)
        made = await repo.add_part(
            conn,
            case_id,
            doc.id,
            n,
            document_id=child,
            filename=member.filename,
            media_type=member.media_type,
            sha256=member.sha256,
            storage_path=prefix,
            size=member.size,
        )
        if made:  # one member in memory at a time
            data = await asyncio.to_thread(Path(member.path).read_bytes)
            await _put_sealed(conn, services, case_id, f"{prefix}/{PART_OBJECT}", data)
            del data
    if found.exhibit:
        await repo.add_exhibit(
            conn,
            case_id,
            doc.id,
            media_type=found.media_type,
            size=size,
            sha256=digest,
            storage_path=doc.storage_path,
        )
    await repo.set_media_type(conn, doc.id, found.media_type)
    if found.pdf_path is None:
        return 0
    return await parser_calls.run(
        parsing.count_pages,
        found.pdf_path,
        LIMITS.max_document_pages,
        timeout=_count_timeout(Path(found.pdf_path).stat().st_size),
    )


WINDOW = 16  # pages cut in one sandbox call: one child opens the document once for all of them


class _Source:
    """One document's pages, cut a few at a time by a sandbox child from a scratch file; nothing but the pages
    being cut is in memory.

    The document is fetched from S3 the first time a page is wanted (a Word file, email or picture is converted
    first) and the file is deleted as soon as the last of its waiting pages is done (or by `close`, on any
    failure). A window of the next waiting pages is cut together; if that call fails, each page is cut alone, so
    only a page that fails by itself is lost (`SandboxError`, a code and nothing else).
    """

    def __init__(self, ctx: JobContext, services: PipelineServices, document_id: uuid.UUID) -> None:
        self.ctx, self.services, self.document_id = ctx, services, document_id
        self.wanted: list[int] = []  # 0-based pages still to cut, ascending
        self.lock = asyncio.Lock()
        self.files: contextlib.AsyncExitStack | None = None  # holds the scratch file while the document is open
        self.path: Path | None = None
        self.cut_pages: dict[int, bytes] = {}
        self.failed: dict[int, str] = {}  # page -> the code its cut failed with, until its page asks
        self.lost: set[int] = set()  # pages whose cut failed and was reported: never cut again in a later window
        self.timeouts = 0  # cuts of this document that timed out
        self.abandoned = False  # too many timed out: nothing more is cut from this document

    async def _file(self) -> Path:
        if self.path is not None:
            return self.path
        async with self.ctx.transaction() as conn:
            doc = await repo.document_to_read(conn, self.document_id)
        filename = doc.filename
        files = contextlib.AsyncExitStack()
        try:
            path = await files.enter_async_context(_download(self.ctx, self.services, doc))
            if convert.sniff(await asyncio.to_thread(_head, path)) != convert.PDF:  # a Word file, an email, a picture
                async with _unpacked(path, filename) as found:
                    assert found.pdf_path is not None
                    await files.aclose()  # the original goes; the converted PDF takes its place
                    files = contextlib.AsyncExitStack()
                    path = await files.enter_async_context(_scratch())
                    await asyncio.to_thread(shutil.copyfile, found.pdf_path, path)
        except BaseException:
            await files.aclose()
            raise
        self.files, self.path = files, path
        return path

    async def _fetch(self, index: int) -> None:
        path = await self._file()
        window = [
            i
            for i in self.wanted
            if i >= index and i not in self.lost and i not in self.failed and i not in self.cut_pages
        ][:WINDOW] or [index]
        found, failed = await cut_window(str(path), window, gave_up=lambda: self.abandoned, spent=self._spent)
        self.cut_pages.update(found)
        self.failed.update(failed)

    async def _spent(self, error: sandbox.SandboxError) -> None:
        """DP-09 review P5: a cut that timed out is counted against the document. A few of them and the document
        is marked damaged and no more of it is cut, so a hostile file costs a bounded time (never one timeout per
        page). The pages not yet cut are listed as lost by the caller."""
        if error.code != "timed_out":
            return
        self.timeouts += 1
        if self.timeouts >= MAX_TIMED_OUT_CUTS and not self.abandoned:
            self.abandoned = True
            log.warning("document cut stopped after %d timed-out cuts", self.timeouts)  # a count only
            async with self.ctx.transaction() as conn:
                await repo.mark_damaged(conn, self.document_id)

    async def cut(self, index: int) -> bytes:
        async with self.lock:
            if index not in self.cut_pages and index not in self.failed:
                await self._fetch(index)
            if index in self.failed:
                self.lost.add(index)  # pages start in any order: a later page's window must not cut this one again
                raise sandbox.SandboxError(self.failed.pop(index))
            return self.cut_pages.pop(index)

    async def finished_one(self, index: int) -> None:
        self.wanted.remove(index)
        if not self.wanted:
            await self.close()

    async def close(self) -> None:
        async with self.lock:
            files, self.files, self.path = self.files, None, None
            self.cut_pages.clear()
            if files is not None:
                await files.aclose()


def _splits() -> asyncio.Semaphore:
    return _shared(_SPLITS, asyncio.get_running_loop(), 1)


async def _split(ctx: JobContext, services: PipelineServices) -> None:
    if pipeline_progressive_ready() or ingest.ONE_PASS.get():  # it takes the split's turn itself, after the scan
        await ingest.split(ctx, services, LIMITS, _stop(ctx), _splits())
        return
    async with _splits():  # one split at a time in this process: its memory is the worker's biggest spike
        await _split_documents(ctx, services)


async def _split_documents(ctx: JobContext, services: PipelineServices) -> None:
    while True:
        async with ctx.transaction() as conn:
            documents = await repo.clean_unsplit(conn, ctx.case_id)
        if not documents:
            break
        for doc in documents:
            try:
                async with _download(ctx, services, doc) as path:
                    async with ctx.transaction() as conn:
                        try:
                            count = await _unpack(conn, services, ctx.case_id, doc, path)
                        except (pikepdf.PasswordError, pikepdf.PdfError) as error:  # F2: this file stops
                            log.warning("document could not be opened: %s", type(error).__name__)  # class only, no text
                            reason = "locked" if isinstance(error, pikepdf.PasswordError) else "damaged"
                            await repo.mark_unopened(conn, ctx.case_id, doc.id, reason)
                            continue
                        except sandbox.SandboxError as error:  # DP-09: a child hung or died
                            if not parser_calls.is_input_fault(error):
                                raise  # no child could run it: not the file's doing, so the job is retried
                            log.warning("document could not be opened: sandbox %s", error.code)  # a code only
                            await repo.mark_unopened(conn, ctx.case_id, doc.id, "damaged")
                            continue
                        except TooManyPages:  # DP-04: over the per-document cap
                            await repo.mark_unopened(conn, ctx.case_id, doc.id, "too_many_pages")
                            continue
                        await repo.lock_bundle_numbering(conn, ctx.case_id)  # the bundle's total is read under the lock
                        if await repo.last_page_no(conn, ctx.case_id) + count > LIMITS.max_bundle_pages:
                            await repo.mark_unopened(conn, ctx.case_id, doc.id, "too_many_pages")  # DP-04: bundle cap
                            continue
                        await repo.add_pages(conn, ctx.case_id, doc.id, count)
                        replaced = await repo.link_replacements(conn, ctx.case_id)
                        await repo.link_splits(conn, ctx.case_id)
                        if replaced:  # queued here too: this job may fail before it ends and queues its own
                            await focus_job.queue_scoring_with(conn, ctx.case_id)
            except Altered:
                log.warning("document bytes differ from the upload; the document is not opened")  # no ids, no text
                async with ctx.transaction() as conn:
                    await repo.mark_unopened(conn, ctx.case_id, doc.id, "altered")
    async with ctx.transaction() as conn:
        waiting = await repo.pages_without_image(conn, ctx.case_id)
    sources: dict[uuid.UUID, _Source] = {}
    for page in waiting:
        sources.setdefault(page.document_id, _Source(ctx, services, page.document_id)).wanted.append(page.source_index)
    finished = 0

    async def make(page: repo.PageRow) -> None:
        nonlocal finished
        source = sources[page.document_id]
        index = page.source_index
        try:
            page_pdf = await source.cut(index)
            pictures = await _pictures(page_pdf, page.rotation)
        except sandbox.SandboxError as error:
            if not parser_calls.is_input_fault(error):
                raise  # no child could run it: the job is retried, the page is not listed as lost
            # DP-09: a parser child hung or died on this page. No stand-in is stored as the page: its image stays
            # unset so a later run cuts it again, and it is listed meanwhile as a page we could not read.
            log.warning("page could not be cut or pictured: %s", error.code)  # a code only
            # TODO(read_failure): `page_analysis.read_failure` (audit 16) allows only `ocr_failed` and `altered`;
            # recording `ocr_failed` here would merge a lost page with a failed OCR call, so a value of its own
            # (and the reader, report and final-check slices' handling of it) is needed first. Until then a lost
            # page is told apart by `text_source` being null with an unset image.
            async with ctx.transaction() as conn:
                await repo.mark_lost(conn, page.id)
            await source.finished_one(index)
            finished += 1
            return
        image_path = paths.page_image_path(ctx.case_id, page.id)
        thumbnail_path = paths.thumbnail_path(ctx.case_id, page.id)
        page_path = paths.page_pdf_path(ctx.case_id, page.id)
        sealed = await seal_all(
            ctx,
            services,
            [(page_path, page_pdf), (thumbnail_path, pictures.thumbnail), (image_path, pictures.image)],
        )
        page_hash = hashlib.sha256(page_pdf).hexdigest()  # kept with the page, checked when it is read again
        picture_hash = hashlib.sha256(pictures.image).digest()
        del page_pdf, pictures
        for path, blob in sealed:  # S3 with no connection held
            await services.storage.put(path, blob)
        del sealed
        async with ctx.transaction() as conn:
            await recut(conn, page.id)
            await repo.set_image(conn, page.id, image_path, page_hash)
            await first_version(conn, ctx, page, picture_hash)
        await source.finished_one(index)
        finished += 1
        if finished % 25 == 0:
            await ctx.progress(min(30, 30 * finished // len(waiting)), step="split")

    try:
        await bounded(waiting, make, _width(STORAGE_CONCURRENCY), _stop(ctx), label=lambda page: page.bundle_page_no)
    finally:
        for source in sources.values():
            await source.close()


async def _pictures(page_pdf: bytes, rotation: int) -> Pictures:
    """The page picture and thumbnail, drawn and JPEG-encoded in a sandbox child (`SandboxError` if it hangs or
    dies)."""
    return await parser_calls.run(parsing.pictures, page_pdf, rotation)


_batch_cap: contextvars.ContextVar[int | None] = contextvars.ContextVar("pipeline_batch_cap", default=None)


def cap_checkouts(ctx: JobContext, services: PipelineServices) -> None:
    """A page-batch job (the parent with the flag on, or a child) holds at most its share of the worker's pool: the
    pool less its reserve over the jobs the worker runs at once (`ctx.limit_checkouts`). `_width` keeps every
    `bounded()` width inside the same number (ADR 0038, "Bounds on concurrency")."""
    cap = checkout_cap(pool_max=ctx.database.max_size, concurrency=services.worker_concurrency)
    ctx.limit_checkouts(cap)
    _batch_cap.set(cap)


def _width(wanted: int) -> int:
    """`wanted` in an ordinary job; at most the checkout cap while the job is capped (the worker clears its limit when
    the handler ends, so a stale cap on a reused context is ignored). The sort step's gate (`_database_gate`) sets
    `job_checkouts` too, so inside it a cap left on a reused context would apply."""
    cap = _batch_cap.get()
    return wanted if cap is None or job_checkouts.get() is None else min(wanted, cap)


# Shared by every job sorting in this process: the connections their database work holds (by pool), and the model
# calls they have in flight or waiting for a request slot (by kit).
_sort_checkouts: weakref.WeakKeyDictionary[Any, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_sort_calls: weakref.WeakKeyDictionary[Any, asyncio.Semaphore] = weakref.WeakKeyDictionary()


def _shared(gates: weakref.WeakKeyDictionary[Any, asyncio.Semaphore], owner: Any, size: int) -> asyncio.Semaphore:
    """The one gate for `owner`, made with `size` permits the first time it is asked for."""
    gate = gates.get(owner)
    if gate is None:
        gate = gates[owner] = asyncio.Semaphore(size)
    return gate


@contextlib.contextmanager
def _database_gate(ctx: JobContext) -> Iterator[None]:
    """Model calls run far more at once than the pool has connections (a call holds none while the model answers),
    so for this block tasks hold at most the pool less its reserve and wait their turn for a permit
    (`Database.job()` takes one). Every job sorting on the same pool shares the permits, so several cases at once
    cannot crowd the pool. A page-batch job keeps its own, smaller limit. No task may take a second connection
    while it holds one."""
    if job_checkouts.get() is not None:
        yield
        return
    cap = checkout_cap(pool_max=ctx.database.max_size, concurrency=1)
    token = job_checkouts.set(_shared(_sort_checkouts, ctx.database, cap))
    try:
        yield
    finally:
        job_checkouts.reset(token)


class _SortReport:
    """The highest count the sort step has put on its job row, when this run of it began, and the lock that keeps
    the writes in order."""

    def __init__(self) -> None:
        self.done = 0
        self.started = time.monotonic()
        self.lock = asyncio.Lock()


_sort_reports: weakref.WeakKeyDictionary[Any, _SortReport] = weakref.WeakKeyDictionary()


def _start_sort_clock(ctx: JobContext) -> None:
    """The time left is measured from here: a resumed job measures only the pages it reads now."""
    _sort_reports[ctx] = _SortReport()


def _seconds_left(report: _SortReport, total: int) -> int | None:
    """At the rate measured so far; nothing to say before the first page or after the last."""
    if not 0 < report.done < total:
        return None
    return round((time.monotonic() - report.started) / report.done * (total - report.done))


async def _report_batch(ctx: JobContext, scope: BatchScope | None, done: int, total: int) -> None:
    """The sort step's progress after every finished batch, whatever the page count: the bundle's own job puts
    `done` of `total` on its row; a page-batch child puts the run's live counts on the parent's. Batches run
    side by side and can finish out of order, so a count lower than one already written is not written (the
    core writes `step_done` as given, only `pct` can be held up), and `pct` is sent monotone."""
    if scope is None:
        report = _sort_reports.setdefault(ctx, _SortReport())
        async with report.lock:
            if done < report.done:
                return
            report.done = done
            await ctx.progress(
                min(55, 40 + 15 * done // total),
                eta_seconds=_seconds_left(report, total),
                step="sort",
                step_done=done,
                step_total=total,
                monotone=True,
            )
    else:
        await _tick(ctx, scope)


async def _tick(ctx: JobContext, scope: BatchScope) -> None:
    """A page-batch child puts the run's progress on the parent's row (its own transaction, never the one that
    completes its batch). Counts and codes only."""
    async with ctx.transaction() as conn:
        await repo.report_progress(conn, scope.run_job_id)


def _stop(ctx: JobContext, scope: BatchScope | None = None) -> Stop:
    """Whether the expert asked to stop processing after this job was queued. A page-batch child asks about its
    run's parent (`scope.run_job_id`), so the parent's check and the children's are one rule."""
    job = ctx.job_id if scope is None else scope.run_job_id

    async def asked() -> bool:
        async with ctx.transaction() as conn:
            return await repo.cancel_requested(conn, job)

    return asked


async def _may_write(conn: AsyncConnection, scope: BatchScope, page_id: uuid.UUID) -> bool:
    """The write guard for a page-batch child. False: this page is set aside, skip it. `BatchRunClosed`: the run is
    closed or purged, so the child ends its step rather than read the rest of its pages for nothing (F64)."""
    if await repo.batch_write_allowed(conn, scope.batch_id, page_id):
        return True
    if not await repo.batch_run_open(conn, scope.batch_id):
        raise BatchRunClosed
    return False


async def _hold_for_run(ctx: JobContext) -> None:
    """The first step of every job that used the case lock to wait for the bundle (ADR 0038, build step 9).

    While a page-batch run is busy the job pauses `busy_processing`: the worker ends its queue row and leaves it
    `paused` (the code is not resumable), and the sweep hands it back once the case is no longer busy. With no run
    (the flag off) nothing is ever busy and the job starts at once."""
    async with ctx.transaction() as conn:
        busy = await repo.case_busy(conn, ctx.case_id, sorted(RESUMABLE_PAUSES))
    if busy:
        raise ProcessingPaused("busy_processing")


async def _page_pdf(conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, page_id: uuid.UUID) -> bytes:
    path = paths.page_pdf_path(case_id, page_id)
    return await services.crypto.decrypt(conn, case_id, await services.storage.get(path), purpose=path)


async def _opened_words(
    conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, page_id: uuid.UUID
) -> list[tuple[str, str]]:
    return [
        (
            w.word_id,
            (
                await services.crypto.decrypt(conn, case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id))
            ).decode(),
        )
        for w in await repo.words_of(conn, page_id)
    ]


def _places(wanted: Sequence[str], words: Sequence[tuple[str, str]]) -> Iterator[tuple[int, int]]:
    """Each unbroken run of `words`, as (first, last) place, that reads exactly as `wanted` once both are cut
    into rule 2's atoms (`provenance.atoms`: "1.5" is not "15", "<60" is not "60")."""
    target = provenance.atoms(" ".join(wanted))
    if not target:
        return
    marks = list(takewhile(lambda text: not provenance.atoms(text), reversed(wanted)))[::-1]
    for start in range(len(words)):
        for end in range(start, len(words)):
            found = provenance.atoms(" ".join(text for _, text in words[start : end + 1]))
            if found == target:  # the words with no atoms at the end of `wanted` ("-") go with it, in their order
                for text in marks:
                    if end + 1 >= len(words) or words[end + 1][1] != text:
                        break
                    end += 1
                yield start, end
                break
            if len(found) > len(target):  # not `>=`: a "%" in a word of its own changes an atom, not their number
                break


def _same_words(wanted: Sequence[str], value: str | None, words: Sequence[tuple[str, str]]) -> list[str] | None:
    """The ids of the first such run in which the fact's value still passes the provenance check."""
    texts = dict(words)
    for start, end in _places(wanted, words):
        ids = [word_id for word_id, _ in words[start : end + 1]]
        if value is None or provenance.supported(value, ids, texts):
            return ids
    return None


def _moved_words(
    word_ids: Sequence[str], value: str | None, old: Sequence[tuple[str, str]], new: Sequence[tuple[str, str]]
) -> list[str] | None:
    """Where the words `word_ids` of the old reading stand in the new one, or None when that cannot be told. A fact
    whose words stand apart moves run by run, in the same order on the page; every run must have one possible place.
    Its value must then be shown by one run, or be all the runs read one after another (as the expert checked it)."""
    order = {word_id: n for n, (word_id, _) in enumerate(old)}
    if any(w not in order for w in word_ids):
        return None
    runs: list[list[int]] = []
    for n in sorted(order[w] for w in word_ids):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    unchanged = [t for _, t in old] == [t for _, t in new]  # the same text: every word is where it was
    if len(runs) < 2:
        if unchanged:
            same = [new[n][0] for n in runs[0]] if runs else []
            if same and (value is None or provenance.supported(value, same, dict(new))):
                return same
        return _same_words([old[order[w]][1] for w in word_ids], value, new)
    if unchanged:
        placed = [(run[0], run[-1]) for run in runs]
    else:
        choices: list[list[tuple[int, int]]] = []
        for run in runs:
            by_end: dict[int, tuple[int, int]] = {}
            for start, end in _places([old[n][1] for n in run], new):
                best = by_end.get(end)
                if best is None or abs(end - start + 1 - len(run)) < abs(end - best[0] + 1 - len(run)):
                    by_end[end] = (start, end)
            choices.append(list(by_end.values()))
        # The earliest and the latest places that keep the order: they agree only when there is just one way.
        earliest: list[tuple[int, int]] = []
        for options in choices:
            after = earliest[-1][1] if earliest else -1
            nearest = min((o for o in options if o[0] > after), key=lambda o: o[1], default=None)
            if nearest is None:
                return None
            earliest.append(nearest)
        latest: list[tuple[int, int]] = []
        for options in reversed(choices):
            before = latest[-1][0] if latest else len(new)
            latest.append(max((o for o in options if o[1] < before), key=lambda o: o[0]))
        if latest[::-1] != earliest:
            return None
        placed = earliest
    groups = [[new[n][0] for n in range(start, end + 1)] for start, end in placed]
    ids = [word_id for group in groups for word_id in group]
    if value is None:
        return ids
    texts = dict(new)
    shown = [a for group in groups for a in provenance.atoms(" ".join(texts[w] for w in group))]
    if provenance.supported(value, ids, texts):
        return ids
    return ids if not provenance.has_hidden_characters(value) and provenance.atoms(value) == shown else None


def _moved_fields(
    fields: Mapping[str, Sequence[str]],
    word_ids: Sequence[str],
    old: Mapping[str, str],
    found: Sequence[str],
    new: Mapping[str, str],
) -> dict[str, list[str]]:
    """Each field's words in the new reading, for a fact whose words `word_ids` now read as `found`: the new words
    holding the same atoms as the field's old ones did. A word with no atoms of its own ("<", "%") is placed by what
    it says and the atoms before it, and also goes with a neighbour whose atom it changes."""

    def places(ids: Sequence[str], texts: Mapping[str, str]) -> dict[str, set[object]]:
        out: dict[str, set[object]] = {}
        start = 0
        for word_id in ids:
            end = start + len(provenance.atoms(texts[word_id]))
            out[word_id] = set(range(start, end)) or {(start, texts[word_id].strip())}
            start = end
        return out

    def joins(first: str, second: str) -> bool:
        a, b = provenance.atoms(new[first]), provenance.atoms(new[second])
        return (not a or not b) and provenance.atoms(f"{new[first]} {new[second]}") != a + b

    before, after = places(word_ids, old), places(found, new)
    moved = {}
    for name, ids in fields.items():
        cited = set().union(*(before.get(i, set()) for i in ids))
        here = {i for i in found if after[i] & cited}
        for first, second in zip(found, found[1:], strict=False):
            if (first in here or second in here) and joins(first, second):
                here |= {first, second}
        if here:
            moved[name] = [i for i in found if i in here]
    return moved


async def _settle(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    before: list[tuple[str, str]],
    page: OcrPage,
    crypto: CaseCrypto,
    placed: bool = True,
) -> None:
    """A page read again: each checked fact moves onto the same words (logged as `remapped`), or is
    flagged "Please check". Words with no place on the picture (`placed=False`, typed out) give no box."""
    old = dict(before)
    new = [(w.id, w.text) for w in page.words]
    polygons = {w.id: list(w.polygon) for w in page.words}
    moved: dict[uuid.UUID, tuple[list[str], dict[str, float] | None, dict[str, list[str]]]] = {}
    logged: list[tuple[uuid.UUID, list[str], list[str]]] = []
    lost: list[uuid.UUID] = []
    for fact_id, word_ids, value, fields in await repo.checked_facts(conn, case_id, page_id, crypto):
        found = _moved_words(word_ids, value, before, new)
        if found is None:
            lost.append(fact_id)
        else:
            box = extract.box(found, polygons, page.width, page.height) if placed else None
            in_order = [w for w, _ in before if w in word_ids]
            moved[fact_id] = (found, box, _moved_fields(fields, in_order, old, found, dict(new)))
            logged.append((fact_id, word_ids, found))
    await repo.settle_facts(conn, page_id, moved)
    if logged:
        await log_remaps(conn, case_id, logged)
    if lost:
        await flag_for_recheck(conn, case_id, lost)


def _the_page(result: OcrResult) -> OcrPage:
    """The one page of an answer for a one-page document. Anything else (no page, more, or a page not numbered 1)
    is not an answer for this page: it is treated as a failed read, so no words from a wrong page are stored (DP-01)."""
    if len(result.pages) != 1 or result.pages[0].number != 1:
        raise OcrFailed("malformed_response")
    return result.pages[0]


def _region(services: PipelineServices) -> str:
    """The cell's region from the cell config the model kit holds. A residency record never carries a guess: with
    no region the same configuration error the kit raises is raised here."""
    region = str(getattr(getattr(services.kit, "settings", None), "region", "") or "").strip()
    if not region:
        raise ConfigError("REGION not set")
    return region


async def _read_words(
    ctx: JobContext, services: PipelineServices, scope: BatchScope | None = None, halted: asyncio.Event | None = None
) -> None:
    """Reads the words of every page without them. A page-batch child passes its `scope`: only its page range is
    read, every page write goes through the write guard, and the case-wide language pass is left to the parent.
    Once `halted` is set (page events: extraction stopped), no further page is read."""
    first, last = (None, None) if scope is None else (scope.first_page_no, scope.last_page_no)
    async with ctx.transaction() as conn:
        waiting = await repo.pages_without_words(conn, ctx.case_id, first=first, last=last)
        case_pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        spoken, locale = case_pack.language, case_pack.locale
        numbers = await repo.page_numbers_by_id(conn, ctx.case_id)
    run = steplog.current()

    async def read(page_id: uuid.UUID) -> None:
        # Short transaction to read, no connection while S3 or Azure answers, short transaction to write.
        async with ctx.transaction() as conn:
            state = await repo.reading_state(conn, page_id)
            before = await _opened_words(conn, services, ctx.case_id, page_id)
            typing = None
            if state.typed is not None:
                typing = await services.crypto.decrypt(
                    conn, ctx.case_id, state.typed, purpose=transcription_purpose(page_id)
                )
        page_pdf = None
        if typing is None:
            path = paths.page_pdf_path(ctx.case_id, page_id)
            blob = await services.storage.get(path)
            async with ctx.transaction() as conn:
                page_pdf = await services.crypto.decrypt(conn, ctx.case_id, blob, purpose=path)
        straightened = False
        failure: str | None = None
        altered = (
            page_pdf is not None
            and state.content_sha256 is not None
            and not hmac.compare_digest(hashlib.sha256(page_pdf).hexdigest(), state.content_sha256)
        )
        if page_pdf is None:
            page, source = typed((typing or b"").decode()), "expert"
        else:
            found: OcrPage | None = None
            if not altered:  # PV-07: nothing is read from a page file that is not the one that was cut
                try:
                    found = await sandbox.run(parsing.text_layer, page_pdf)
                except sandbox.SandboxError as exc:  # DP-09 review P4: no usable text layer, so the page goes to OCR
                    if not parser_calls.is_input_fault(exc):
                        raise  # no child could run it: the job is retried
                    log.warning("text layer could not be checked: %s", exc.code)  # a code only
            source = "embedded"
            if altered:  # PV-07: the page file is not the one that was cut; nothing is read from it
                log.warning("page file differs from when it was cut; it is not read")  # no ids, no text
                failure = "altered"
                found = OcrPage(number=1, width=1.0, height=1.0, words=())
                source = "ocr"
            elif found is None:
                if services.ocr is None:
                    raise ProcessingPaused("model_unavailable")
                try:
                    # One account-wide slot per page sent: the submits a second and the pages in flight are
                    # shared by every bundle (no connection is held while waiting for it).
                    async with _ocr_slot(ctx, services):
                        answer = await services.ocr.analyse(page_pdf, "layout", locale=locale)
                    async with ctx.transaction() as conn:  # PV-18: model, API version, region and job; no text
                        await record_call(
                            conn,
                            case_id=ctx.case_id,
                            task="page_read",
                            result=answer,
                            region=_region(services),
                            job_id=ctx.job_id,
                        )
                    found = _the_page(answer)
                except OcrFailed as exc:  # F4: this page alone is marked unreadable; the rest carry on
                    if run is not None:
                        run.page_failed(numbers.get(page_id), exc, "failed")
                    found = OcrPage(number=1, width=1.0, height=1.0, words=())
                    failure = "ocr_failed"  # PV-10: not the same as a page that was read and has no words
                except ServiceBusy as exc:  # F5: back-off spent; the job waits and is retried later
                    if run is not None:
                        run.page_failed(numbers.get(page_id), exc, "paused")
                    raise ProcessingPaused("service_busy") from None
                source = "ocr"
            assert found is not None  # a text layer, an OCR answer, or the empty page of a failed read
            turn = state.rotation
            if source == "ocr" and not before and not state.rotation and not state.straightened:
                turn = quarter_turn(found.angle)  # first reading of a scan: store it the right way up
                straightened = turn != 0
            page = sanitised(turned(found, turn))
        reading = assess(page, source)
        straightened_hash = None
        if straightened and page_pdf is not None:
            pictures = await _pictures(page_pdf, turn)
            straightened_hash = hashlib.sha256(pictures.image).digest()
            thumbnail_path = paths.thumbnail_path(ctx.case_id, page_id)
            image_path = paths.page_image_path(ctx.case_id, page_id)
            for path, blob in await seal_all(
                ctx, services, [(thumbnail_path, pictures.thumbnail), (image_path, pictures.image)]
            ):
                await services.storage.put(path, blob)  # S3 with no connection held
        async with ctx.transaction() as conn:
            lanes_on = services.kit is not None and services.kit.settings.lanes.enabled
            if before or lanes_on or pipeline_progressive_ready():
                # Lock order: before `store_words` or the settling of facts touches a row.
                await page_states.lock_bundle_revisions(conn)
            if scope is not None and not await _may_write(conn, scope, page_id):
                return  # the page was set aside meanwhile: write nothing (F64)
            rows: list[repo.WordRow] = []
            for n, word in enumerate(page.words, start=1):
                sealed = await services.crypto.encrypt(
                    conn, ctx.case_id, word.text.encode(), purpose=paths.word_purpose(page_id, word.id)
                )
                polygon = list(word.polygon)
                rows.append(
                    (
                        page_id,
                        ctx.case_id,
                        n,
                        word.id,
                        sealed,
                        polygon,
                        word.confidence,
                        word.handwritten,
                        word.struck,
                        source,
                    )
                )
            if straightened and page_pdf is not None:
                await repo.set_straightened(conn, page_id, turn)
            # a lost page (never read) that is cut again and now has words is readable; any other flag is kept
            recovered = state.first_reading and bool(rows)
            await repo.store_words(
                conn,
                page_id,
                rows,
                source=source,
                confidence=reading.confidence,
                handwriting=reading.handwriting or state.handwriting,
                unreadable=reading.unreadable or (state.unreadable and source != "expert" and not recovered),
                size=None if source == "expert" else (page.width, page.height),
                read_failure=failure,
            )
            if straightened_hash is not None:
                await page_versions.new_source_version(
                    conn,
                    ctx.case_id,
                    page_id,
                    f"straighten:{ctx.job_id}",
                    straightened_hash,
                    rotation=turn,
                    straightened=True,
                )
            elif failure == "altered":
                await _altered_version(conn, ctx, page_id)
            await page_versions.new_text_version(
                conn,
                ctx.case_id,
                page_id,
                f"ocr:{ctx.job_id}",
                [
                    WordForFingerprint(w.id, n, list(w.polygon), w.text.encode(), w.handwritten, w.struck)
                    for n, w in enumerate(page.words, start=1)
                ],
                services.crypto,
            )
            await repo.set_language(conn, page_id, language.detect(" ".join(w.text for w in page.words), spoken))
            if before:
                await _settle(conn, ctx.case_id, page_id, before, page, services.crypto, placed=source != "expert")
            elif page.words and (lanes_on or pipeline_progressive_ready()):
                await repo.forget_extraction(conn, [page_id])  # its first words: it has not been extracted yet
            if pipeline_progressive_ready():
                await repo.walk(conn, {page_id: ("failed", "ocr_failed") if failure else ("words_available", None)})

    async def read_unless_halted(page_id: uuid.UUID) -> None:
        if halted is None or not halted.is_set():
            await read(page_id)

    try:
        await bounded(
            waiting,
            read_unless_halted,
            _width(ocr_concurrency(services)),
            _stop(ctx, scope),
            label=lambda page_id: numbers.get(page_id),
        )
    except BatchRunClosed:
        return
    if scope is not None:
        return
    await _name_language(ctx, services, spoken)


async def _altered_version(conn: AsyncConnection, ctx: JobContext, page_id: uuid.UUID) -> None:
    """PV-07: the page file is not the one that was cut, so what the expert read of it no longer counts."""
    current = await page_versions.current_source(conn, ctx.case_id, page_id)
    await page_versions.new_source_version(
        conn,
        ctx.case_id,
        page_id,
        f"altered:{ctx.job_id}",
        None if current is None else current.picture_sha256,
        rotation=0 if current is None else current.rotation,
        straightened=False if current is None else current.straightened,
        force=True,
    )


async def _name_language(ctx: JobContext, services: PipelineServices, spoken: str | None = None) -> None:
    """Names the language of every page read that has enough words and none yet. Case-wide, so a page-batch run's
    parent does it once, after every child has read its pages (and looks up the pack's language itself)."""
    if spoken is None:
        async with ctx.transaction() as conn:
            spoken = services.packs.for_case(await repo.case_codes(conn, ctx.case_id)).language

    async def name_language(page_id: uuid.UUID) -> None:
        async with ctx.transaction() as conn:
            stored = await repo.words_of(conn, page_id)
            text = " ".join(
                [
                    (
                        await services.crypto.decrypt(
                            conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                        )
                    ).decode()
                    for w in stored
                ]
            )
            await repo.set_language(conn, page_id, language.detect(text, spoken))

    async with ctx.transaction() as conn:
        unnamed = await repo.pages_without_language(conn, ctx.case_id, language.MIN_WORDS)
    await bounded(unnamed, name_language, _width(DB_CONCURRENCY), _stop(ctx))


async def _ask(
    ctx: JobContext,
    services: PipelineServices,
    task: Any,
    pack: Any,
    who: Any,
    text: str,
    subject: str,
    provider: str | None = None,
    *,
    cut_off_raises: bool = False,
) -> dict[str, Any] | None:
    """One model call (a page or a batch of pages). Uses ``run_detached`` so no pool connection
    is held during slot waits or the model call itself. `provider="bedrock"` asks Bedrock alone.
    An answer cut off at the output cap returns None, or raises `OutputTruncated` with `cut_off_raises`."""
    assert services.kit is not None
    try:
        return await services.kit.run_detached(
            ctx.database,
            ctx.case_id,
            task,
            pack=pack,
            text=text,
            names=who.names,
            dates_of_birth=who.dates_of_birth,
            subject=subject,
            job_id=ctx.job_id,
            provider=provider,
        )
    except OutputTruncated:
        if cut_off_raises:
            raise  # the caller makes the call smaller or wider (`asking.answer_group`)
        return None
    except InvalidOutput:
        return None


@dataclass(frozen=True)
class _LoadedPage:
    stored: list[Any]
    size: tuple[float, float] | None
    texts: dict[str, str]
    ordered: list[tuple[str, str]]
    struck: set[str]
    text: str
    subject: str
    masked: masked.Masked  # what was hidden from the model, to read its answer back
    read_failure: str | None = None  # why the page has no words: `ocr_failed`, or `altered` (PV-07, PV-10)
    stripped: str = ""  # `plain_text` with identifiers stripped
    header: str = ""  # what `text` puts before the page's own words: the page before's, stripped
    spans: list[pii.Span] = field(default_factory=list)  # the identifiers in `plain_text`


async def _load_page(
    ctx: JobContext,
    services: PipelineServices,
    pack: Any,
    who: Any,
    page_id: uuid.UUID,
) -> _LoadedPage:
    """A page's words opened, and the identifier-stripped one-word-per-line text T-07b is asked about."""
    async with ctx.transaction() as conn:
        stored = await repo.words_of(conn, page_id)
        size = await repo.page_size(conn, page_id)
        failure = await repo.read_failure(conn, page_id)
        texts = {
            w.word_id: (
                await services.crypto.decrypt(
                    conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                )
            ).decode()
            for w in stored
        }
        header = ""
        before = await repo.previous_page_words(conn, page_id, extract.HEADER_WORDS)
        if before is not None:
            before_id, top = before
            header = " ".join(
                [
                    (
                        await services.crypto.decrypt(
                            conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(before_id, w.word_id)
                        )
                    ).decode()
                    for w in top
                ]
            )
    ordered = [(w.word_id, texts[w.word_id]) for w in stored]
    struck = {w.word_id for w in stored if w.struck}
    plain = extract.plain_text(ordered)
    stripped = pii.strip(plain, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth)
    text = extract.page_text(ordered, stripped.text) if ordered else ""
    found = pii.spans(plain, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth)
    hidden = masked.Masked(ordered, text, found)
    own = len(text)
    if header:
        cap = pii.strip(header, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth)
        text = extract.with_header(text, cap.text)
    return _LoadedPage(
        stored, size, texts, ordered, struck, text, page_subject(ordered), hidden, failure,
        stripped.text, text[: len(text) - own], list(found),
    )  # fmt: skip


def _different_facts(kept: Sequence[Mapping[str, Any]]) -> int:
    """How many facts an answer gives, one it lists again counted once, as they are stored."""
    return len({repo.fact_key(str(f["kind"]), str(f["value"]), f["word_ids"], f.get("fields") or {}) for f in kept})


def _entries_of(
    output: Mapping[str, Any] | None,
    ordered: list[tuple[str, str]],
    struck: set[str],
    pack: Any,
    dates_of_birth: Sequence[date] = (),
    lines: Mapping[str, int] | None = None,
    received: date | None = None,
) -> tuple[list[repo.NewEntry], int]:
    """The page's entries that pass provenance (overlaps trimmed), an entry that holds two or more lines that
    start with different printed dates split into one entry per dated line, each dated from the dates printed
    inside it (never a birth date, recorded or printed after a birth label), and the count dropped. A two-digit
    year is not read in a century here: the entry stays `please_check`, and the repair job, which runs after
    the pages, reads it back from the day the bundle was received."""
    positions = {word_id: n for n, (word_id, _) in enumerate(ordered, start=1)}
    sorted_entries = extract.sort_entries(output, positions, pack)
    entries = []
    for whole in sorted_entries.kept:
        for e in extract.split_at_dated_lines(whole, ordered, struck, lines, pack, dates_of_birth):
            when, basis = extract.entry_date(
                e, ordered, struck, pack, dates_of_birth, lines, len(ordered), received=received
            )
            entries.append(
                repo.NewEntry(
                    kind=e.kind,
                    first_n=e.first_n,
                    last_n=e.last_n,
                    author_role=e.author_role,
                    specialty=e.specialty,
                    event_date=when,
                    date_basis=basis,
                )
            )
    return entries, sorted_entries.rejected


def _new_facts(
    kept: Sequence[Mapping[str, Any]],
    ordered: list[tuple[str, str]],
    struck: set[str],
    lines: Mapping[str, int],
    polygons: Mapping[str, list[float]],
    size: tuple[float, float],
    pack: Any,
    who: Any,
    received: date,
    *,
    from_lanes: bool = False,
) -> list[repo.NewFact]:
    """The page's facts to store, one for each of `kept` (already checked against their words): result rows checked,
    dates repaired and judged, fields kept only where the page supports them. A fact `from_lanes` may cite words that
    stand apart: when its own words do, its date adds no words to those it cites."""
    width, height = size
    facts: list[repo.NewFact] = []
    results = pack.focus_rule_facts().results
    live = {w: t for w, t in ordered if w not in struck}
    printed = date_repair.printed_on([(w, t) for w, t in ordered if w not in struck], lines, pack)
    date_words = {w for d in printed for w in d.word_ids}  # a date split over words is no figure either
    layout = result_rows.Layout([(w, polygons[w]) for w, _ in ordered])
    read = [f.get("fields") or {} for f in kept if results is not None and f["kind"] == results.fact_kind]
    units, flags = (
        {str(fields[key]) for fields in read if key and fields.get(key)}
        for key in ((results.unit, results.flag) if results is not None else (None, None))
    )
    for f in kept:
        fields = dict(f.get("fields") or {})
        doubt = None
        if results is not None and f["kind"] == results.fact_kind:
            checked = result_rows.check_or_mark(
                results, fields, str(f["value"]), f["word_ids"], live, layout, date_words, units, flags
            )
            doubt = checked.doubt
            fields = {k: v for k, v in fields.items() if k not in checked.leave_out}
        dated = date_repair.date_a_fact(
            str(f["kind"]),
            fields,
            f["word_ids"],
            ordered,
            struck,
            lines,
            pack,
            anchor=received,
            dates_of_birth=who.dates_of_birth,
        )
        when, basis = dates.checked(dated.when, dated.basis, who.dates_of_birth, received)
        extra = dated.cite
        facts.append(
            repo.NewFact(
                kind=str(f["kind"]),
                fields=extract.checked_fields(str(f["kind"]), fields, f["word_ids"], ordered, struck, when, pack),
                value=str(f["value"]),
                word_ids=date_repair.cited_with(f["word_ids"], extra, ordered, apart=from_lanes)
                if extra
                else list(f["word_ids"]),
                bbox=extract.box(f["word_ids"], polygons, width, height),
                event_date=when,
                date_basis=basis,
                date_word_ids=dated.date_word_ids,
                doubtful=doubt is not None,
            )
        )
    return facts


async def _extract(
    ctx: JobContext,
    services: PipelineServices,
    scope: BatchScope | None = None,
    only: Collection[uuid.UUID] | None = None,
) -> int:
    """Extracts every page waiting for it, in batches of up to `extract.pages_per_call` pages sent to
    the model in one call (one call per batch, not per page, to stay inside the account-wide Bedrock
    on-demand throughput ceiling). Returns how many pages were extracted.

    A batch is asked at most twice as a whole (`asking.answer_group`). When the answer is empty it is split
    and asked in halves; when it leaves pages out, just those pages are asked again on their own, so a page
    is only marked `invalid_output` after being asked about alone (or in a small group).

    A page with enough words but little or nothing kept (`coverage.reason_for`'s `no_facts` or
    `low_coverage`) is asked once more, on its own; the second answer replaces the first only when
    it keeps strictly more facts and is not itself refused.

    A page-batch child passes its `scope`: only its page range is extracted, pages brought back from quarantine
    were reset by the parent, every page write goes through the write guard, and no progress is reported on the
    child's own row.

    `only` narrows it to pages the caller has claimed (progressive.py), which reports progress itself.
    """
    first, last = (None, None) if scope is None else (scope.first_page_no, scope.last_page_no)
    async with ctx.transaction() as conn:
        if scope is None:
            await repo.reset_undone(conn, ctx.case_id)
        waiting = await repo.pages_to_extract(conn, ctx.case_id, first=first, last=last)
        if only is not None:
            waiting = [page for page in waiting if page[0] in only]
        if waiting:
            pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
            who = await services.identity(conn, ctx.case_id)
            received = await repo.received_day(conn, ctx.case_id)  # a two-digit year is read back from it
    if not waiting:
        await _link_pages(ctx, services, scope)
        return 0
    if services.kit is None:
        raise ProcessingPaused("model_unavailable")
    steplog.tap_usage(services.kit)
    if services.kit.settings.lanes.enabled:
        from app.features.pipeline import lane_extract  # it builds on this module

        return await lane_extract.extract_by_lanes(ctx, services, scope, waiting, pack, who, received, only is not None)
    limits = services.kit.primary_limits  # the first-choice provider's own ceilings
    task = extract.task_for(pack, limits.max_output_tokens)
    bedrock_task = extract.task_for(pack)  # a re-split call goes to Bedrock, whose answer limit is the default
    model_id = model_for(services.kit.settings, task.model)
    size = extract.pages_per_call(services.kit.settings.extraction_batch_size, limits.pages_per_call)
    entry_floor = services.kit.settings.entry_coverage_floor
    batches = [waiting[i : i + size] for i in range(0, len(waiting), size)]
    done = 0
    # The first pause or error any batch met. No new call is asked for after it; calls already waiting for a slot
    # or in back-off are still sent (after `cost_guard` the kit's re-check refuses them; after `service_busy` or
    # `model_unavailable` they run their own retry schedule).
    halted: Exception | None = None

    def halt(error: Exception) -> None:
        nonlocal halted
        halted = halted or error

    def heard[T](work: Callable[[T], Awaitable[None]]) -> Callable[[T], Awaitable[None]]:
        """`work`, with any error it raises noted at once, before the items still running go on."""

        async def run(item: T) -> None:
            try:
                await work(item)
            except BatchRunClosed:
                raise
            except Exception as exc:
                halt(exc)
                raise

        return run

    calls = _shared(_sort_calls, services.kit, limits.concurrency)

    async def ask(*args: Any, **kwargs: Any) -> dict[str, Any] | None:
        async with calls:
            if halted is not None:  # asked once the call's turn has come: the wait can be long
                raise halted
            try:
                return await _ask(*args, **kwargs)
            except ProcessingPaused as exc:
                halt(exc)
                raise

    async def one_batch(batch: Sequence[tuple[uuid.UUID, int]]) -> None:
        with steplog.batch_usage([page_no for _, page_no in batch]) as usage:
            await batch_body(batch, usage)

    async def batch_body(batch: Sequence[tuple[uuid.UUID, int]], usage: steplog.BatchUsage) -> None:
        nonlocal done
        loaded: dict[uuid.UUID, _LoadedPage] = {}

        async def load(item: tuple[uuid.UUID, int]) -> None:
            loaded[item[0]] = await _load_page(ctx, services, pack, who, item[0])

        await bounded(list(batch), heard(load), _width(CONCURRENCY), _stop(ctx, scope))
        askable = [(page_id, page_no) for page_id, page_no in batch if loaded[page_id].stored]
        answers: dict[int, Mapping[str, Any]] = {}
        asked = False

        def refused(page: tuple[uuid.UUID, int], answer: Mapping[str, Any]) -> bool:
            here = loaded[page[0]]
            return bool(extract.sort_facts(here.masked.restore(answer), here.texts, here.struck).refused)

        async def ask_pages(
            group: Sequence[tuple[uuid.UUID, int]], answered: dict[int, Mapping[str, Any]]
        ) -> dict[int, Mapping[str, Any]]:
            """One call for the group, asked twice if a page failed provenance. A group with no usable answer
            at all (cut off at the output limit) is split in half and each half asked again, down to single
            pages, so one oversized answer never costs the pages their extraction."""
            # A lone page keeps its own subject (`_load_page`'s `page_subject(ordered)`), so a batch of
            # one page can still replay a recording made before batching existed; a real batch's subject
            # is the hash of its pages' own subjects, in order.
            subject = (
                loaded[group[0][0]].subject
                if len(group) == 1
                else page_subject((str(page_no), loaded[page_id].subject) for page_id, page_no in group)
            )

            def subject_of(part: Sequence[tuple[uuid.UUID, int]]) -> str:
                # A smaller group (a split, or the pages left out) keeps the same rules: a lone page its own subject.
                if len(part) == 1:
                    return loaded[part[0][0]].subject
                if len(part) == len(group):
                    return subject
                return page_subject((str(no), loaded[pid].subject) for pid, no in part)

            def text_of(part: Sequence[tuple[uuid.UUID, int]]) -> str:
                return extract.batch_text([(no, loaded[pid].text) for pid, no in part])

            async def ask_bedrock(part: Sequence[tuple[uuid.UUID, int]], fits: int) -> Mapping[str, Any] | None:
                """The direct API failed for this part and Bedrock cannot take a call this big: only this part is
                asked of Bedrock, in groups it can, and what the other parts already gave is kept."""

                async def on_bedrock(sub: Sequence[tuple[uuid.UUID, int]]) -> Mapping[str, Any] | None:
                    usage.asked(len(sub))
                    return await ask(
                        ctx, services, bedrock_task, pack, who, text_of(sub), subject_of(sub), "bedrock",
                        cut_off_raises=True,
                    )  # fmt: skip

                found: dict[int, Mapping[str, Any]] = {}
                size_ = max(1, fits)
                for i in range(0, len(part), size_):
                    found.update(await answer_group(part[i : i + size_], on_bedrock, refused, answered))
                return {"pages": list(found.values())} if found else None

            async def ask_group(part: Sequence[tuple[uuid.UUID, int]]) -> Mapping[str, Any] | None:
                usage.asked(len(part))
                text, part_subject = text_of(part), subject_of(part)
                try:
                    try:
                        return await ask(ctx, services, task, pack, who, text, part_subject, None, cut_off_raises=True)
                    except OutputTruncated:
                        # A page cut off on its own is asked once with the provider's wider cap (and, if it is
                        # still cut off, given up by `answer_group`); a group is split by `answer_group`.
                        wider = limits.widest_output_tokens
                        if len(part) > 1 or wider <= task.max_tokens:
                            raise
                        return await ask(
                            ctx, services, replace(task, max_tokens=wider), pack, who, text, part_subject, None,
                            cut_off_raises=True,
                        )  # fmt: skip
                except TooLargeForFallback as too_large:
                    return await ask_bedrock(part, too_large.pages_per_call)

            return await answer_group(group, ask_group, refused, answered)

        unanswered: set[uuid.UUID] = set()  # pages a pause or an error left without a complete answer: read again later
        if askable:
            asked = True
            answered: dict[int, Mapping[str, Any]] = {}
            try:
                answers = await ask_pages(askable, answered)
            except Exception as exc:  # noqa: BLE001 - kept in `halted` and raised once the paid answers are stored
                halt(exc)
                answers = {
                    no: answered[no]
                    for page_id, no in askable
                    if no in answered and not refused((page_id, no), answered[no])
                }
                unanswered = {page_id for page_id, no in askable if no not in answers}

        async def finish_page(item: tuple[uuid.UUID, int]) -> None:
            nonlocal done
            page_id, page_no = item
            loaded_page = loaded[page_id]
            stored, size_, texts = loaded_page.stored, loaded_page.size, loaded_page.texts
            ordered, struck = loaded_page.ordered, loaded_page.struck
            raw_output = answers.get(page_no) if stored else None
            output = loaded_page.masked.restore(raw_output) if raw_output is not None else None
            kept: list[Any] = []
            reason: str | None = None
            refusal_codes: list[str] = []
            if not stored:  # a page OCR could not read (F4) has nothing to ask the model about
                reason = loaded_page.read_failure or "no_words"  # an OCR failure is not a page read as empty (PV-10)
            elif output is None:
                reason = "invalid_output" if asked else "no_words"
            else:
                result = extract.sort_facts(output, texts, struck)
                kept, refusal_codes = result.kept, result.codes
                reason = (
                    "not_in_words" if result.refused else None
                )  # the published label; the codes are in refusal_codes
            found = dates.find([(w, t) for w, t in ordered if w not in struck], pack)
            polygons = {w.word_id: w.polygon for w in stored}
            width, height = size_ or (
                max((x for w in stored for x in w.polygon[0::2]), default=1.0) or 1.0,
                max((y for w in stored for y in w.polygon[1::2]), default=1.0) or 1.0,
            )
            evidence = extract.sort_evidence(output, ordered, struck, pack)
            lines = dates.line_numbers([(w.word_id, w.polygon) for w in stored])
            entries: list[Any] | None
            entries, entries_rejected = _entries_of(output, ordered, struck, pack, who.dates_of_birth, lines, received)
            if stored and output is None:
                entries = None  # no usable answer: not "no entries"; the page is left for a person
            if reason is None and stored and output is not None:
                reason = coverage.reason_for(ordered=ordered, struck=struck, kept=kept, entries=entries) or (
                    coverage.few_words_reason(ordered=ordered, struck=struck, kept=kept, entries=entries)
                )
            thin_entries = (
                reason is None
                and entries is not None
                and coverage.entry_reason(
                    ordered=ordered,
                    struck=struck,
                    entries=entries,
                    floor=entry_floor,
                )
                is not None
            )
            if reason in ("no_facts", "low_coverage") or thin_entries:  # little to show: ask once more, on its own
                again_text = extract.batch_text([(page_no, loaded_page.text)])
                try:
                    async with second_asks:
                        again_raw = await ask(ctx, services, task, pack, who, again_text, loaded_page.subject)
                except Exception as exc:  # noqa: BLE001 - kept in `halted`, raised when the batch is done
                    halt(exc)
                    return  # the second ask is still owed: the page is left to be read again
                again = extract.pages_of(again_raw).get(page_no) if again_raw is not None else None
                if again is not None:
                    again = loaded_page.masked.restore(again)
                    again_result = extract.sort_facts(again, texts, struck)
                    again_entries, again_rejected = _entries_of(
                        again, ordered, struck, pack, who.dates_of_birth, lines, received
                    )
                    first_count, again_count = _different_facts(kept), _different_facts(again_result.kept)
                    more_facts = again_count > first_count
                    wider = again_count >= first_count and coverage.entry_coverage(
                        ordered=ordered, struck=struck, entries=again_entries
                    ) > coverage.entry_coverage(ordered=ordered, struck=struck, entries=entries or [])
                    if not again_result.refused and (more_facts or (thin_entries and wider)):
                        output, kept = dict(again), again_result.kept
                        evidence = extract.sort_evidence(output, ordered, struck, pack)
                        entries, entries_rejected = again_entries, again_rejected
                        reason = coverage.reason_for(ordered=ordered, struck=struck, kept=kept, entries=entries)
            facts = _new_facts(kept, ordered, struck, lines, polygons, (width, height), pack, who, received)
            async with writes, ctx.transaction() as conn:
                if pipeline_progressive_ready():
                    await page_states.lock_bundle_revisions(conn)  # before any row lock
                if scope is not None and not await _may_write(conn, scope, page_id):
                    return  # the page was set aside meanwhile: write nothing (F64)
                sealed = None
                if output is not None:
                    first = await _first_answer(conn, services, ctx.case_id, page_id)
                    kept_answer = {**output, FIRST_ANSWER: first} if first is not None else dict(output)
                    sealed = await services.crypto.encrypt(
                        conn, ctx.case_id, json.dumps(kept_answer).encode(), purpose=paths.extraction_purpose(page_id)
                    )
                await repo.store_extraction(
                    conn,
                    ctx.case_id,
                    page_id,
                    source_type=output.get("source_type") if output else None,
                    facts=facts,
                    sealed=sealed,
                    needs_human=reason is not None and reason not in coverage.LIGHT_REASONS,
                    reason=reason,
                    task=task.task_id,
                    model_id=model_id,
                    prompt_version=task.prompt_version,
                    printed_dates=dates.printed_dates(found, who.dates_of_birth),
                    availability_evidence=evidence,
                    entries=entries,
                    entries_rejected=entries_rejected,
                    refusal_codes=refusal_codes,
                    crypto=services.crypto,
                )
                if pipeline_progressive_ready():  # checked in the transaction that stores its rows
                    failure: FailureReason | None = None
                    if loaded_page.read_failure:
                        failure = "ocr_failed"
                    elif stored and output is None:
                        failure = "extraction_failed"
                    await repo.walk(conn, {page_id: ("failed" if failure else "checked", failure)})
            done += 1

        async def finish_alone(item: tuple[uuid.UUID, int]) -> None:
            """One page that cannot be stored costs only itself: the answer's other pages are paid for."""
            try:
                await finish_page(item)
            except BatchRunClosed:
                raise
            except Exception as exc:  # noqa: BLE001 - kept in `halted`, raised when the batch is done
                halt(exc)

        # Pages with little to show are asked again alongside each other; their writes still go one at a time.
        still = [item for item in batch if item[0] not in unanswered]
        await bounded(still, finish_alone, _width(CONCURRENCY))
        usage.log(ctx.job_id, ctx.case_id)
        if only is None:
            await _report_batch(ctx, scope, done, len(waiting))
        if halted is not None:
            raise halted

    second_asks = asyncio.Semaphore(_width(_extract_concurrency(ctx, services)))  # shared by every batch
    writes = asyncio.Lock()
    if scope is None and only is None:
        _start_sort_clock(ctx)
    try:
        with _database_gate(ctx):
            await bounded(batches, heard(one_batch), _width(_extract_concurrency(ctx, services)), _stop(ctx, scope))
    except BatchRunClosed:
        return 0
    finally:
        if done and pipeline_progressive_ready():  # one full revision a round; each page's move chains its own
            async with ctx.transaction() as conn:
                await page_states.lock_bundle_revisions(conn)
                await page_states.record_revision(conn, ctx.case_id)
    if scope is None and only is None:
        await ctx.progress(55, step="sort", step_done=len(waiting), step_total=len(waiting))
    return len(waiting)


async def _suggest_quarantine(ctx: JobContext, services: PipelineServices) -> None:
    """Suggests the pages whose identifiers are not the case subject's (F25). Never hides a page; the
    identifiers are compared in memory and never stored."""
    async with ctx.transaction() as conn:
        candidates = await repo.pages_for_identity(conn, ctx.case_id)
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
    found: dict[uuid.UUID, dict[str, set[str]]] = {}

    async def one(page_id: uuid.UUID) -> None:
        async with ctx.transaction() as conn:
            stored = await repo.words_of(conn, page_id)
            ordered = [
                (
                    w.word_id,
                    (
                        await services.crypto.decrypt(
                            conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                        )
                    ).decode(),
                )
                for w in stored
                if not w.struck
            ]
        found[page_id] = quarantine.identifiers(extract.plain_text(ordered), pack)

    await bounded(candidates, one, _width(DB_CONCURRENCY), _stop(ctx))
    flagged = quarantine.suggest({p: found[p] for p in candidates}, quarantine.known(who.dates_of_birth))
    if flagged:
        async with ctx.transaction() as conn:
            await repo.add_suggestions(conn, ctx.case_id, flagged, quarantine.REASON)


async def _link_pages(ctx: JobContext, services: PipelineServices, scope: BatchScope | None = None) -> None:
    """With the lanes on, the links over page breaks still to be made from what is stored; otherwise nothing."""
    if services.kit is not None and services.kit.settings.lanes.enabled:
        from app.features.pipeline import lane_extract  # it builds on this module

        await lane_extract.link_stored(ctx, services, scope)


async def _sort(ctx: JobContext, services: PipelineServices) -> None:
    """Extraction, then (when any page was extracted) the wrong-person check across the bundle."""
    if await _extract(ctx, services):
        await _suggest_quarantine(ctx, services)


async def _compared_words(
    conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, page_id: uuid.UUID
) -> list[duplicates.Word]:
    stored = await repo.words_of(conn, page_id)
    texts = [
        (
            await services.crypto.decrypt(conn, case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id))
        ).decode()
        for w in stored
    ]
    return duplicates.tokens([(t, w.handwritten, w.struck) for t, w in zip(texts, stored, strict=True)])


async def _duplicates(ctx: JobContext, services: PipelineServices) -> None:
    async with ctx.transaction() as conn:
        failed = await repo.unhashable_pages(conn, ctx.job_id)  # a resume or retry does not ask again
        unhashed = [p for p in await repo.pages_to_hash(conn, ctx.case_id) if p not in failed]
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
    await _hash_pages(ctx, services, unhashed)
    await _compare_copies(ctx, services, pack)


async def _hash_pages(ctx: JobContext, services: PipelineServices, unhashed: Sequence[uuid.UUID]) -> None:
    """The picture and word hashes of each page, from which likely copies are found."""
    async with ctx.transaction() as conn:
        numbers = await repo.page_numbers_by_id(conn, ctx.case_id)

    async def hash_one(page_id: uuid.UUID) -> None:
        path = paths.thumbnail_path(ctx.case_id, page_id)
        blob = await services.storage.get(path)  # S3 with no connection held
        async with ctx.transaction() as conn:
            words = await _compared_words(conn, services, ctx.case_id, page_id)
            thumbnail = await services.crypto.decrypt(conn, ctx.case_id, blob, purpose=path)
        try:
            picture = await parser_calls.run(parsing.picture_hash, thumbnail)  # a crash gets one more go
        except sandbox.SandboxError as error:  # DP-09: no hash, so never compared as a copy; a later job tries
            if not parser_calls.is_input_fault(error):
                raise
            log.warning("picture could not be hashed: %s", error.code)  # a code only
            await ctx.step(f"{repo.NO_HASH_STEP}{page_id.hex}", _noop)
            return
        typed = sum(1 for w in words if not w.handwritten)
        async with ctx.transaction() as conn:
            await repo.store_hashes(conn, page_id, picture, duplicates.word_hash(words), typed)

    await bounded(
        unhashed, hash_one, _width(STORAGE_CONCURRENCY), _stop(ctx), label=lambda page_id: numbers.get(page_id)
    )


async def _compare_copies(
    ctx: JobContext, services: PipelineServices, pack: Any, these: set[uuid.UUID] | None = None
) -> None:
    """Sets aside the pages that copy an earlier one. With `these` (page events), only those pages are decided, each
    against the pages before it and nothing after, so the decision is the same whatever order pages arrived in."""
    async with ctx.transaction() as conn:
        states = await repo.copy_states(conn, ctx.case_id)
        own = await repo.pages_stored_by(conn, ctx.case_id)  # the only ones whose words this case can open
    signatures = [
        duplicates.Signature(s.page_id, s.page_no, s.picture, s.words, s.typed_words)
        for s in states
        if s.picture is not None and s.words is not None and s.page_id in own
    ]
    if these is not None:
        upto = max((s.page_no for s in states if s.page_id in these), default=0)
        signatures = [s for s in signatures if s.page_no <= upto]
    # Only a page with its hashes can be compared, so only it is marked compared: the rest wait for a later job.
    hashed = {s.page_id for s in signatures}
    new: set[object] = {
        s.page_id for s in states if not s.checked and s.page_id in hashed and (these is None or s.page_id in these)
    }
    if not new:
        return
    pairs = duplicates.likely_pairs(signatures, new=new)
    words: dict[object, list[duplicates.Word]] = {}

    async def load(page_id: uuid.UUID) -> None:
        async with ctx.transaction() as conn:
            words[page_id] = await _compared_words(conn, services, ctx.case_id, page_id)

    await bounded(
        sorted({p.page_id for pair in pairs for p in pair}, key=str),
        load,  # type: ignore[arg-type]
        _width(DB_CONCURRENCY),
    )
    # a header or footer is a run that starts or ends several pages; with `these`, of the pages the later one is
    # like, so that it does not depend on which other pages are decided with it
    everywhere = duplicates.edge_runs(words.values()) if these is None else None
    local: dict[object, Any] = {}
    same = []
    for a, b in pairs:
        common = everywhere
        if common is None:
            if b.page_id not in local:
                like = {p.page_id for x, y in pairs if y.page_id == b.page_id for p in (x, y)}
                local[b.page_id] = duplicates.edge_runs([words[i] for i in like])
            common = local[b.page_id]
        if duplicates.same_content(words[a.page_id], words[b.page_id], pack, common):
            same.append((a.page_id, b.page_id))
    found = duplicates.originals(
        same,
        {s.page_id: s.page_no for s in states},
        copy_of={s.page_id: s.copy_of for s in states},
        new=new | {later.page_id for _, later in pairs},  # an earlier page hashed late has later copies
        kept={s.page_id for s in states if s.status == "kept"},
    )
    async with ctx.transaction() as conn:
        await repo.set_aside(conn, {uuid.UUID(str(k)): uuid.UUID(str(v)) for k, v in found.items()})
        await repo.mark_checked(conn, [uuid.UUID(str(p)) for p in new])


async def _gaps(ctx: JobContext, services: PipelineServices) -> None:
    """Where a record source goes quiet: worked out again from every page each run (code only)."""
    async with ctx.transaction() as conn:
        rules = gaps.Rules.from_pack(services.packs.for_case(await repo.case_codes(conn, ctx.case_id)))
        await repo.store_gaps(conn, ctx.case_id, gaps.find(await repo.gap_pages(conn, ctx.case_id), rules))


FIRST_ANSWER = "first_answer"  # the sealed raw answer keeps the page's first reading beside the latest one


async def _first_answer(
    conn: AsyncConnection, services: PipelineServices, case_id: uuid.UUID, page_id: uuid.UUID
) -> Any | None:
    """What the model first said about the page, kept when the page is read again (nothing is overwritten): the
    earlier sealed answer's own `first_answer`, else that answer itself; None when the page was never read."""
    sealed = await repo.sealed_extraction(conn, page_id)
    if sealed is None:
        return None
    earlier = json.loads(
        await services.crypto.decrypt(conn, case_id, sealed, purpose=paths.extraction_purpose(page_id))
    )
    return earlier.get(FIRST_ANSWER, earlier)


async def _missing(ctx: JobContext, services: PipelineServices) -> None:
    """T-07c: each document a page mentions, asked once, with only the reference's own words."""
    async with ctx.transaction() as conn:
        waiting = await repo.pages_to_match(conn, ctx.case_id)
        if not waiting:
            return
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        pages = await repo.gap_pages(conn, ctx.case_id)
    if services.kit is None:
        raise ProcessingPaused("model_unavailable")
    steplog.tap_usage(services.kit)
    task = missing.task_for(pack)

    async def one(page: tuple[uuid.UUID, int]) -> None:
        page_id, page_no = page
        async with ctx.transaction() as conn:
            sealed = await repo.sealed_extraction(conn, page_id)
            output: dict[str, Any] = {}
            if sealed is not None:
                output = json.loads(
                    await services.crypto.decrypt(conn, ctx.case_id, sealed, purpose=paths.extraction_purpose(page_id))
                )
            references = output.get("references_out") or []
            if not references:  # nothing to ask, so its words are not read: only marked as checked
                await repo.add_missing(conn, ctx.case_id, page_id, [])
                return
            stored = await repo.words_of(conn, page_id)
            texts = {
                w.word_id: (
                    await services.crypto.decrypt(
                        conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                    )
                ).decode()
                for w in stored
            }
        ordered = [(w.word_id, texts[w.word_id]) for w in stored]
        struck = {w.word_id for w in stored if w.struck}
        found = dates.find([(w, t) for w, t in ordered if w not in struck], pack)
        subject_page = page_subject(ordered)
        items: list[repo.NewMissing] = []
        for k, ref in enumerate(references, start=1):
            word_ids = [str(w) for w in ref.get("word_ids") or []]
            cited = [texts[w] for w in word_ids if w in texts]
            if not word_ids or len(cited) != len(word_ids):
                continue
            when, basis = dates.event_date(ref.get("date"), found, pack)
            ref_date = when if basis == "printed" else None
            shown = missing.candidates(pages, ref_date, page_no)
            text = missing.request_text(f"p{page_no}-r{k}", cited, ref_date, shown)
            answer = await _ask(ctx, services, task, pack, who, text, reference_subject(subject_page, ref["word_ids"]))
            # A refused answer closes nothing: the document stays listed as missing. So does a page the model was
            # not shown (the citing page is never shown).
            answer = answer or {}
            matched = answer.get("matched_page")
            if matched is not None and int(matched) in {p.page_no for p in shown}:
                continue
            item_id = uuid.uuid4()
            words = missing.description(str(ref.get("described_document") or ""), cited)
            async with ctx.transaction() as conn:
                sealed_words = await services.crypto.encrypt(
                    conn, ctx.case_id, words.encode(), purpose=paths.missing_description_purpose(item_id)
                )
            items.append(
                repo.NewMissing(
                    id=item_id,
                    reference_key=f"r{k}",
                    word_ids=word_ids,
                    sealed=sealed_words,
                    reference_date=ref_date,
                    confidence=float(answer["confidence"]) if answer.get("confidence") is not None else None,
                )
            )
        async with ctx.transaction() as conn:
            await repo.add_missing(conn, ctx.case_id, page_id, items)

    await bounded(waiting, one, _width(CONCURRENCY), _stop(ctx), label=lambda item: item[1])


async def _missing_step(ctx: JobContext, services: PipelineServices) -> None:
    await _gaps(ctx, services)
    await _missing(ctx, services)


async def _embed(ctx: JobContext, services: PipelineServices, scope: BatchScope | None = None) -> None:
    """Embeds each page not yet embedded by the cell's embedder, from its text with identifiers
    stripped (rule 7). A page embedded by an older model is embedded again. A page-batch child passes its `scope`:
    only its page range, and every page write goes through the write guard."""
    embedder = services.embedder
    first, last = (None, None) if scope is None else (scope.first_page_no, scope.last_page_no)
    async with ctx.transaction() as conn:
        waiting = await repo.pages_to_embed(conn, ctx.case_id, embedder.model, first=first, last=last)
        if not waiting:
            return
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)

    async def prepare(page_id: uuid.UUID) -> pii.Stripped:
        async with ctx.transaction() as conn:
            stored = await repo.words_of(conn, page_id)
            ordered = [
                (
                    w.word_id,
                    (
                        await services.crypto.decrypt(
                            conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                        )
                    ).decode(),
                )
                for w in stored
            ]
        return pii.strip(extract.plain_text(ordered), pack=pack, names=who.names, dates_of_birth=who.dates_of_birth)

    texts: dict[uuid.UUID, pii.Stripped] = {}

    async def read(page_id: uuid.UUID) -> None:
        texts[page_id] = await prepare(page_id)

    try:
        for start in range(0, len(waiting), embed.BATCH):
            chunk = waiting[start : start + embed.BATCH]
            texts.clear()
            await bounded(chunk, read, _width(DB_CONCURRENCY), _stop(ctx, scope))
            ready = [page_id for page_id in chunk if page_id in texts]
            vectors = await embed.embed_batches(embedder, [texts[page_id] for page_id in ready])
            stored_pages = 0
            async with ctx.transaction() as conn:
                for page_id, vector in zip(ready, vectors, strict=True):
                    if scope is not None and not await _may_write(conn, scope, page_id):
                        continue  # the page was set aside meanwhile: write nothing (F64)
                    await repo.store_embedding(conn, ctx.case_id, page_id, embedder.model, vector)
                    stored_pages += 1
            if (run := steplog.current()) is not None:
                run.batch_pages += stored_pages
    except BatchRunClosed:
        return


async def _ready(ctx: JobContext, services: PipelineServices) -> None:
    """Pages split in this job are ready: the case leaves `processing` and the named expert is told
    once (the kind only, never case text)."""
    async with ctx.transaction() as conn:
        opened = await repo.activate_case(conn, ctx.case_id)
        if not opened and not await repo.split_in_job(conn, ctx.case_id, ctx.job_id):
            return
        if not await repo.claim_ready_notice(conn, ctx.case_id):
            return  # another job already told them about these pages
        expert, organisation = await repo.case_people(conn, ctx.case_id)
        await notifications.notify(
            conn, services.mailer, person_id=expert, organisation_id=organisation, kind=READY, case_id=ctx.case_id
        )


STEP_CONCURRENCY = {
    "split": STORAGE_CONCURRENCY,
    "ocr": OCR_CONCURRENCY,  # the default; `ocr_concurrency(services)` is what the step uses
    "sort": CONCURRENCY,
    "duplicates": STORAGE_CONCURRENCY,
    "missing": CONCURRENCY,
    "embed": DB_CONCURRENCY,
}


def ocr_concurrency(services: PipelineServices) -> int:
    """Pages of one job sent to OCR at once: the cell's `AZURE_OCR_CONCURRENCY` (the account-wide cap on the same
    thing is enforced by the slot limiter), or the default without a kit."""
    return services.kit.settings.azure_ocr_concurrency if services.kit is not None else OCR_CONCURRENCY


def _step_concurrency(step: str, services: PipelineServices) -> int:
    return ocr_concurrency(services) if step == "ocr" else STEP_CONCURRENCY[step]


def _ocr_slot(ctx: JobContext, services: PipelineServices) -> contextlib.AbstractAsyncContextManager[None]:
    if services.kit is None:  # no limiter wired (a stand-in OCR in a test)
        return contextlib.nullcontext()
    return services.kit.slot(ctx.database, ctx.case_id, ctx.job_id, "azure_ocr")


def _extract_concurrency(ctx: JobContext, services: PipelineServices) -> int:
    """Batches of pages worked on at once: the provider's own limit on calls. Jobs sorting together share that many
    calls (`_sort_calls`). The pool does not bound it (`_database_gate` holds the database work around the calls)."""
    return services.kit.primary_limits.concurrency if services.kit is not None else CONCURRENCY


def _pending(services: PipelineServices, step: str) -> steplog.Pending:
    """What a step has to do when it starts: (unit, to do, already done), for its start line."""

    async def count(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[str, int, int]:
        if step == "split":
            return "documents", len(await repo.clean_unsplit(conn, case_id)), 0
        waiting: dict[str, Callable[[AsyncConnection, uuid.UUID], Awaitable[Sequence[object]]]] = {
            "ocr": repo.pages_without_words,
            "sort": repo.pages_to_extract,
            "duplicates": repo.pages_to_hash,
            "missing": repo.pages_to_match,
        }
        if step == "embed":
            todo = len(await repo.pages_to_embed(conn, case_id, services.embedder.model))
        else:
            todo = len(await waiting[step](conn, case_id))
        return "pages", todo, max(0, len(await repo.page_numbers(conn, case_id)) - todo)

    return count


async def run_step(ctx: JobContext, services: PipelineServices, step: str) -> None:
    """One step of the bundle job, with its start and end lines (steplog)."""
    stages: dict[str, Callable[[JobContext, PipelineServices], Awaitable[None]]] = {
        "split": _split,
        "ocr": _read_words,
        "sort": _sort,
        "duplicates": _duplicates,
        "missing": _missing_step,
        "embed": _embed,
    }
    # as logged:
    concurrency = _extract_concurrency(ctx, services) if step == "sort" else _step_concurrency(step, services)
    async with steplog.logged_step(ctx, step, _pending(services, step), concurrency):
        await stages[step](ctx, services)


STEP_STARTS = {"split": 0, "ocr": 30, "sort": 40, "duplicates": 55, "missing": 70}


async def _run_steps(ctx: JobContext, services: PipelineServices, steps: Sequence[str]) -> None:
    for step in steps:
        await ctx.progress(STEP_STARTS[step], step=step)
        await run_step(ctx, services, step)
        await ctx.step(step, _noop)


async def _finish(ctx: JobContext, services: PipelineServices) -> None:
    await run_step(ctx, services, "embed")
    await _ready(ctx, services)
    await focus_job.queue_scoring(ctx)
    await _reconcile(ctx)
    await ctx.progress(100, step=STEPS[-1])


async def _reconcile(ctx: JobContext) -> None:
    """Brings the case's page versions and obligations up to what its pages hold now (`review_reconcile`), as the last
    thing a pipeline run does. A failure here never fails the run: the ledger then says "not reconciled", and
    housekeeping queues the reconciliation again."""
    try:
        services = current()
        async with ctx.transaction() as conn:
            pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
            await review_reconcile.reconcile(
                conn,
                ctx.case_id,
                crypto=services.crypto,
                pack=pack,
                event=f"reconcile:{ctx.job_id}",
                job_id=ctx.job_id,
            )
    except Exception as exc:
        log.warning("could not reconcile the review obligations for case %s: %s", ctx.case_id, type(exc).__name__)
        try:
            async with ctx.transaction() as conn:
                await review_reconcile.failed(conn, ctx.case_id)
        except Exception as again:  # the ledger is not trusted all the same (`review_reconcile.started`)
            log.warning("could not mark case %s as not reconciled: %s", ctx.case_id, type(again).__name__)


async def process_bundle(ctx: JobContext) -> None:
    """The bundle job. With no page-batch run for this job (the flag off, the default) it is one job that does every
    step under the case lock. With `PIPELINE_BATCH_PAGES` set it splits, plans the OCR phase and parks;
    `read_page_batch` children read the pages without the case lock; the parent is woken twice more, to plan the
    sort and to run the tail (ADR 0038)."""
    services = current()
    # with the flag off, work the one pass began or was left is still finished by it
    ingest.ONE_PASS.set(not pipeline_progressive_ready() and await ingest.pending(ctx))
    async with ctx.transaction() as conn:
        await review_reconcile.started(conn, ctx.case_id)
        state = await repo.run_state(conn, ctx.job_id)
    if state is not None:
        cap_checkouts(ctx, services)  # a run exists: this job is a batch-mode parent
        await _batch_mode(ctx, services)
        return
    if pipeline_progressive_ready():
        from app.features.pipeline import progressive  # it builds on this module

        await progressive.process(ctx, services)
        return
    if not services.batches.enabled:
        await _run_steps(ctx, services, STEPS)
        await _finish(ctx, services)
        return
    await _run_steps(ctx, services, STEPS[:1])
    if not await _plan_ocr(ctx, services):
        await _run_steps(ctx, services, STEPS[1:])  # too small to batch: the old single job, at its own widths
        await _finish(ctx, services)
        return
    cap_checkouts(ctx, services)
    await _batch_mode(ctx, services)


async def _plan_ocr(ctx: JobContext, services: PipelineServices) -> bool:
    """Plans the run when enough pages still need work: the run, and a batch for every run of pages without words.
    Returns False (nothing written) when the bundle is too small to be worth it; the job then reads inline."""
    settings = services.batches
    async with ctx.transaction() as conn:
        await repo.close_runs(conn, ctx.case_id, ctx.job_id, sorted(RESUMABLE_PAUSES))
        waiting = await repo.pages_to_plan(conn, ctx.case_id)
        if not page_batches.worth_batching(waiting, size=settings.pages, min_pages=settings.min_pages):
            return False
        numbers = await repo.page_numbers_waiting_for_words(conn, ctx.case_id)
        planned = page_batches.plan(
            numbers, size=settings.pages, open_ranges=await repo.open_ranges(conn, ctx.case_id, ctx.job_id)
        )
        await repo.create_run(
            conn,
            ctx.job_id,
            ctx.case_id,
            batch_pages=settings.pages,
            window=settings.window,
            child_queue=job_registry().queue_for(READ_PAGE_BATCH),
        )
        if planned:
            await repo.add_batches(conn, ctx.job_id, ctx.case_id, "ocr", planned)
            await repo.start_phase(conn, ctx.job_id)
        # With nothing to read the run stays `ocr_waiting`: `pipeline_enter` moves it on,
        # or parks it behind an older run.
    if planned:
        await ctx.progress(STEP_STARTS["ocr"], step="ocr")
    return True


async def _plan_sort(ctx: JobContext, services: PipelineServices) -> bool:
    """The parent's first wake: every child has read its pages. Names the languages, brings pages back from
    quarantine into the queue, fixes the bundle's latest date for the children and plans the sort batches. Returns
    True when children were queued (the caller then asks `pipeline_enter` again: it parks the parent unless they
    have already finished)."""
    settings = services.batches
    await _name_language(ctx, services)
    async with ctx.transaction() as conn:
        # Lock order (F62): every run row of the case first, oldest first, before anything else is changed. The run is
        # `ocr_ready` here, so the top-up inside does nothing; the second call below queues the first sort children.
        await repo.start_phase(conn, ctx.job_id)
        await repo.reset_undone(conn, ctx.case_id)
        numbers = [n for _, n in await repo.pages_to_extract(conn, ctx.case_id)]
        anchor = await latest_printed_date(conn, ctx.case_id)
        planned = page_batches.plan(
            numbers, size=settings.pages, open_ranges=await repo.open_ranges(conn, ctx.case_id, ctx.job_id)
        )
        await repo.add_batches(conn, ctx.job_id, ctx.case_id, "sort", planned)
        await repo.set_run_state(conn, ctx.job_id, "sort_waiting", date_anchor=anchor, set_anchor=True)
        if planned:
            await repo.start_phase(conn, ctx.job_id)
    if planned:
        await ctx.progress(STEP_STARTS["sort"], step="sort", monotone=True)
    return bool(planned)


async def _batch_mode(ctx: JobContext, services: PipelineServices) -> None:
    """One wake of a batch-mode parent: the database says what to do (`pipeline_enter`)."""
    while True:
        async with ctx.transaction() as conn:
            verdict = await repo.enter_run(conn, ctx.job_id)
        if verdict == "end":  # the run is over: this job died before its last step, or another run took its place
            await _reconcile(ctx)
            return
        if verdict == "park":
            raise JobParked
        if verdict == "wake_a":
            # Whether or not children were queued, ask again: a child that finished before this row is released
            # could not wake the parent (F57), and `pipeline_enter` says `park` when children are still reading.
            await _plan_sort(ctx, services)
            continue
        await _tail(ctx, services)
        return


async def _tail(ctx: JobContext, services: PipelineServices) -> None:
    """The steps that look across the whole bundle, under the case lock once every child is done."""
    async with ctx.transaction() as conn:
        extracted = await repo.sort_batch_count(conn, ctx.job_id)
    if extracted:
        await ctx.progress(STEP_STARTS["sort"], step="sort", monotone=True)
        await _link_pages(ctx, services)  # between two batches, which neither child may write
        await _suggest_quarantine(ctx, services)
    await _run_steps(ctx, services, STEPS[3:])
    await run_step(ctx, services, "embed")  # the children embedded their pages; this catches any left
    await _ready(ctx, services)
    await focus_job.queue_scoring(ctx)
    async with ctx.transaction() as conn:
        await repo.finish_run(conn, ctx.job_id)
    await _reconcile(ctx)
    await ctx.progress(100, step=STEPS[-1])


async def read_page_batch(ctx: JobContext) -> None:
    """One page-batch child (ADR 0038): reads its pages' words, or extracts them and embeds them, with no case lock,
    then completes its batch (first statement of its own transaction: see `repo.complete_batch`)."""
    services = current()
    cap_checkouts(ctx, services)
    async with ctx.transaction() as conn:
        found = await repo.batch_scope(conn, ctx.job_id)
    if found is None:
        return  # done on an earlier attempt, or its run was closed or purged
    phase, scope = found
    if phase == "ocr":
        async with steplog.timed_step(ctx, "ocr"):
            await _read_words(ctx, services, scope)
    else:
        async with steplog.timed_step(ctx, "sort"):
            await _extract(ctx, services, scope)
        async with steplog.timed_step(ctx, "embed"):
            await _embed(ctx, services, scope)
    async with ctx.transaction() as conn:
        await repo.complete_batch(conn, scope.batch_id)
    await _tick(ctx, scope)


async def _sort_again(ctx: JobContext, services: PipelineServices) -> None:
    """Extraction of pages put back in the queue. With progressive readiness the case leaves `ready` first and comes
    back only once the gaps and missing documents are worked out again."""
    if not pipeline_progressive_ready():
        await _sort(ctx, services)
        return
    from app.features.pipeline import progressive  # it builds on this module

    await progressive.reopen(ctx)
    await progressive.sort(ctx, services)
    await _missing_step(ctx, services)
    await progressive.close(ctx)


async def reprocess_case(ctx: JobContext) -> None:
    """Extracts again every page extracted before the expert opted in (`POST /reprocess`). Words are
    not read again; verified facts never change; new suggestions carry the current model ID."""
    await _hold_for_run(ctx)
    services = current()
    async with ctx.transaction() as conn:
        await review_reconcile.started(conn, ctx.case_id)
        await repo.reset_for_reprocess(conn, ctx.case_id)
    await ctx.progress(40, step="sort")
    await _sort_again(ctx, services)
    await _reconcile(ctx)
    await ctx.progress(100, step="sort")


async def retry_unread_pages(ctx: JobContext) -> None:
    """Extracts again only the pages the model could not read (`POST /transcript/retry`, summary button).

    Their failed marker is cleared and they are extracted the way they were first; pages that read well and
    every verified fact are left alone. A page that fails again is left for a person, and nothing asks again."""
    await _hold_for_run(ctx)
    services = current()
    async with ctx.transaction() as conn:
        await review_reconcile.started(conn, ctx.case_id)
        await repo.reset_unread(conn, ctx.case_id, ctx.job_id)
    await ctx.progress(40, step="sort")
    await _sort_again(ctx, services)
    await ctx.progress(100, step="sort")
    await focus_job.queue_scoring(ctx)  # the entries it added have no pile yet
    await _reconcile(ctx)


async def extract_entries(ctx: JobContext) -> None:
    """Reads entries for pages that have none yet; facts and the page's notes are left as they are.

    Idempotent: a page whose entries are read is skipped, so a rerun asks the model about nothing."""
    await _hold_for_run(ctx)
    services = current()
    async with ctx.transaction() as conn:
        await review_reconcile.started(conn, ctx.case_id)
        waiting = await repo.pages_to_read_entries(conn, ctx.case_id)
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        received = await repo.received_day(conn, ctx.case_id)
    if not waiting:
        await _reconcile(ctx)
        await ctx.progress(100, step="entries")
        return
    if services.kit is None:
        raise ProcessingPaused("model_unavailable")
    task = extract.task_for(pack)
    done = 0

    async def one(page_id: uuid.UUID) -> None:
        nonlocal done
        loaded = await _load_page(ctx, services, pack, who, page_id)
        # The kit asks twice itself before refusing, so a None here is the settled "no usable answer".
        raw = (
            await _ask(ctx, services, task, pack, who, extract.batch_text([(1, loaded.text)]), loaded.subject)
            if loaded.stored
            else None
        )
        answer = extract.pages_of(raw).get(1) if raw is not None else None
        output = loaded.masked.restore(answer) if answer is not None else None
        lines = dates.line_numbers([(w.word_id, w.polygon) for w in loaded.stored])
        entries, rejected = _entries_of(
            output, loaded.ordered, loaded.struck, pack, who.dates_of_birth, lines, received
        )
        async with ctx.transaction() as conn:
            if loaded.stored and output is None:
                await repo.leave_entries_for_person(conn, page_id)
            else:
                await repo.store_entries(
                    conn, ctx.case_id, page_id, entries, rejected=rejected, version=task.prompt_version
                )
        done += 1
        if done % 25 == 0:
            await ctx.progress(
                min(95, 95 * done // len(waiting)), step="entries", step_done=done, step_total=len(waiting)
            )

    await bounded(waiting, one, stop=_stop(ctx))
    await ctx.progress(100, step="entries", step_done=len(waiting), step_total=len(waiting))
    await focus_job.queue_scoring(ctx)
    await _reconcile(ctx)


async def compare_copies(ctx: JobContext) -> None:
    """Compares the pages that were marked compared though they had no picture hash (PR 395; queued by
    `app.pipeline_queue_copy_compare`, migration 0167), then reconciles the case's page versions and obligations
    (migration 0182: also queued once for each case that existed then, and after a focus sort). Code only: stored
    pictures and words, no model or reading service."""
    await _hold_for_run(ctx)
    services = current()
    await _duplicates(ctx, services)
    await _reconcile_now(ctx, services)
    await ctx.progress(100, step="duplicates")


async def _reconcile_now(ctx: JobContext, services: PipelineServices) -> None:
    async with ctx.transaction() as conn:
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        await review_reconcile.reconcile(
            conn,
            ctx.case_id,
            crypto=services.crypto,
            pack=pack,
            event=f"reconcile:{ctx.job_id}",
            job_id=ctx.job_id,
        )


async def reconcile_review(ctx: JobContext) -> None:
    """Reconciles the case's page versions and obligations and does nothing else (migration 0185), so it runs on a case
    on hold: it writes this case's review rows only, asks no model or reading service, starts no job and deletes
    nothing. On a held case no run is reading, so it does not wait for one: a page-batch run the hold stopped would keep
    it, and the pages, waiting until the hold ends."""
    async with ctx.transaction() as conn:
        held = await repo.case_on_hold(conn, ctx.case_id)
    if not held:  # taken off hold since it was queued: runs may be reading again
        await _hold_for_run(ctx)
    await _reconcile_now(ctx, current())


async def repair_fact_dates(ctx: JobContext) -> None:
    """Sets `event_date` on facts and entries that have none, using the same printed-word rules as extraction, and
    takes back or corrects the date of a suggestion nobody has checked when those rules do not give it (BLOCKS-004).

    An entry that has a date of its own is left alone; one dated with a birth date (recorded, or printed after a
    birth label) is dated again, and a card that holds two or more lines starting with different dates is split
    into one entry per dated line. A birth date is never used as an entry's date. The date of birth is often recorded
    after the pages were read, so an entry or an unchecked fact dated before it (or after today) is read again
    with it known: a two-digit year may fit the other century, and what still cannot be right is `please_check`, never
    shown as a plain date. A printed date is never dropped, only marked, and a mark comes off only when the same date
    is read again (facts: `date_repair.repaired`). A second run changes nothing."""
    await _hold_for_run(ctx)
    services = current()
    async with ctx.transaction() as conn:
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        anchor = await repo.received_day(conn, ctx.case_id)
        await repo.mark_impossible_facts(conn, ctx.case_id, min(who.dates_of_birth, default=None), anchor)
        rows = await repo.undated_facts(conn, ctx.case_id)
        entry_rows = await repo.undated_entries(conn, ctx.case_id)
    if not rows and not entry_rows:
        await ctx.progress(100, step="repair")
        return
    by_page: dict[uuid.UUID, tuple[list[repo.UndatedFact], list[repo.UndatedEntry]]] = {}
    for row in rows:
        by_page.setdefault(row.page_id, ([], []))[0].append(row)
    for entry_row in entry_rows:
        by_page.setdefault(entry_row.page_id, ([], []))[1].append(entry_row)
    done = 0
    repaired = 0
    total = len(rows) + len(entry_rows)

    async def one_page(item: tuple[uuid.UUID, tuple[list[repo.UndatedFact], list[repo.UndatedEntry]]]) -> None:
        nonlocal done, repaired
        page_id, (facts, undated) = item
        async with ctx.transaction() as conn:
            stored = await repo.words_of(conn, page_id)
            if not stored:
                done += len(facts) + len(undated)
                return
            texts = {
                w.word_id: (
                    await services.crypto.decrypt(
                        conn, ctx.case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                    )
                ).decode()
                for w in stored
            }
            ranges = await repo.entry_ranges(conn, page_id)
        ordered = [(w.word_id, texts[w.word_id]) for w in stored]
        struck = {w.word_id for w in stored if w.struck}
        lines = dates.line_numbers([(w.word_id, w.polygon) for w in stored])
        page_entries = [
            extract.Entry(
                "", ordered[min(a, len(ordered)) - 1][0], ordered[min(b, len(ordered)) - 1][0], a, b, None, None
            )
            for a, b in ranges
            if a <= len(ordered)
        ]
        sort_again = False  # an entry was split, or its date is another one now
        async with ctx.transaction() as conn:
            for fact in facts:
                got = date_repair.repaired(
                    fact.kind,
                    fact.fields,
                    fact.word_ids,
                    ordered,
                    struck,
                    lines,
                    pack,
                    stored=fact.event_date,
                    basis=fact.date_basis,
                    has_words=fact.date_has_words,
                    checked=fact.status in ("verified", "edited"),
                    anchor=anchor,
                    dates_of_birth=who.dates_of_birth,
                )
                if got is None:
                    continue
                cited = (
                    date_repair.cited_with(fact.word_ids, got.cite, ordered, apart=fact.from_lanes)
                    if got.cite
                    else None
                )
                if await repo.set_fact_event_date(
                    conn,
                    ctx.case_id,
                    fact.fact_id,
                    got.when,
                    got.basis or dates.PLEASE_CHECK,
                    cited,
                    date_word_ids=got.date_word_ids,
                    was=fact.event_date,
                ):
                    repaired += 1
            for row in undated:
                if row.first_n > len(ordered):
                    continue
                first, last = ordered[row.first_n - 1][0], ordered[min(row.last_n, len(ordered)) - 1][0]
                whole = extract.Entry(row.kind, first, last, row.first_n, row.last_n, None, None)
                written = extract.repair_entry_row(
                    whole,
                    ordered,
                    struck,
                    lines,
                    pack,
                    stored=row.event_date,
                    basis=row.date_basis,
                    dates_of_birth=who.dates_of_birth,
                    anchor=anchor,
                    page_size=len(ordered),
                    page_entries=page_entries,
                )
                if written is None:
                    continue
                if len(written) == 1 and row.event_date is None:
                    _, when, basis = written[0]
                    if await repo.set_entry_event_date(conn, row.entry_id, when, basis or dates.PLEASE_CHECK):
                        repaired += 1
                        sort_again = sort_again or when is not None
                    continue
                await repo.replace_entry(
                    conn,
                    row.entry_id,
                    [
                        repo.NewEntry(
                            kind=row.kind, first_n=p.first_n, last_n=p.last_n, event_date=when, date_basis=basis
                        )
                        for p, when, basis in written
                    ],
                )
                repaired += 1
                sort_again = sort_again or len(written) > 1 or written[0][1] != row.event_date
            # New pieces have no pile yet, and what was found in words that moved is gone from the kept one. An entry
            # with another date, or none now, may have to be read in full.
            if sort_again:
                await focus_job.queue_scoring_with(conn, ctx.case_id)
        done += len(facts) + len(undated)
        if done == total or done % 50 == 0:
            await ctx.progress(min(99, 100 * done // total), step="repair")

    await bounded(list(by_page.items()), one_page, DB_CONCURRENCY, _stop(ctx))
    await ctx.progress(100, step="repair")


async def queue_pages(conn: AsyncConnection, case_id: uuid.UUID, page_ids: Sequence[uuid.UUID]) -> uuid.UUID:
    """The `process_pages` entry point other slices call (core/contracts/pipeline.py): the named
    pages are read again (a new page has nothing to read again)."""
    from app.features.pipeline.wiring import registry

    await repo.read_again(conn, case_id, list(page_ids))
    return await registry().enqueue(conn, case_id, PROCESS_PAGES)


async def queue_page_text(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> uuid.UUID:
    """The `extract_page_text` entry point (core/contracts/pipeline.py): the page's words come from
    the expert's typed-out text on the next run, which also extracts it again."""
    from app.features.pipeline.wiring import registry

    if not await repo.read_typed_again(conn, case_id, page_id):
        raise LookupError("the page has no typed-out text")
    return await registry().enqueue(conn, case_id, PROCESS_PAGES)


async def purge_quarantined(conn: AsyncConnection, run_date: date) -> None:
    """Deletes the image and text of each confirmed quarantine that is due by `run_date`: the
    instructing party has been told, or the pack's `quarantine_purge_days` have passed since it was
    confirmed. Files go first, then the rows, in one transaction, so a failed run is simply run
    again."""
    services = current()
    for q in await repo.quarantines_to_purge(conn, run_date):
        days = services.packs.for_case(q.codes).quarantine_purge_days
        if not (q.told or q.confirmed_on + timedelta(days=days) <= run_date):
            continue
        try:
            # One transaction per page: a refused storage delete rolls the row change back, so the page stays
            # confirmed and the next run retries it, while the other pages still go.
            async with conn.transaction():
                await services.storage.delete(await services.storage.list(paths.page_prefix(q.case_id, q.page_id)))
                source = await repo.purge_quarantined_page(conn, q.quarantine_id)
                if source:
                    await services.storage.delete(await services.storage.list_recursive(source))
        except StorageError as exc:
            log.warning("quarantine purge: storage refused quarantine=%s code=%s", q.quarantine_id, exc)
