"""The one pass from a clean scan to page files (ADR 0050 section 1; `PIPELINE_PROGRESSIVE_READY`).

A records file is sent to the scanner while its SHA-256 and length are counted, and kept in memory when it fits the
process's shared `Budget`. Nothing opens it before a clean verdict. Every file is then numbered (file order, page
order within a file) before any page is drawn, and the pages are cut, drawn, sealed and stored a window at a time,
straight from memory: no patient byte is written to the worker's disk. A page's row is written only once its three
files are stored, so the case opens at its first row and a job that stops part-way carries on from the last window.
Page ids come from the document and page index, so files left by a stopped window are written again, not orphaned.

A read after the scan must give the same bytes (SHA-256 and length); if not, the file is scanned once more and then
listed as altered. Logs carry codes and counts only (rule 6).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import pikepdf

from app.core import audit, sandbox
from app.core.config import pipeline_hold_bytes, sandbox_settings
from app.core.contracts.page_states import advance_page, set_processing_state
from app.core.contracts.pipeline import PROCESS_BUNDLE
from app.core.jobs import JobContext
from app.core.scan import ScanOverLimits, ScanResult, ScanUnavailable
from app.features.pipeline import convert, focus_job, parser_calls, parsing, paths, repo, steplog
from app.features.pipeline.render import Pictures
from app.features.pipeline.wiring import PipelineServices

WINDOW = 16  # pages cut in one sandbox call, drawn and stored together
WINDOWS_IN_FLIGHT = 2  # windows whose pages are in memory at once
UPLOADS = 20  # page files being written to storage at once, per window
MAX_TIMED_OUT_CUTS = 3  # as the split step (DP-09)
OVER_LIMIT = "Scanner-Limit-Exceeded"
UNSUPPORTED = "Unsupported-Attachment"
PART_OBJECT = "file"
log = logging.getLogger(__name__)

Stop = Callable[[], Awaitable[bool]]


class Budget:
    """Bytes of whole files one process may hold, shared by every job in it. `take` waits; a file bigger than the
    whole limit takes all of it, so two large files are never held together."""

    def __init__(self, limit: int) -> None:
        self.limit, self.used, self.peak = limit, 0, 0

    def try_take(self, size: int) -> bool:
        if self.used + size > self.limit:
            return False
        self.used += size
        self.peak = max(self.peak, self.used)
        return True

    async def take(self, size: int) -> int:
        """Takes `size` (at most the limit), waiting for room. Returns what was taken, for `give`. A caller must
        hold nothing else of the budget while it waits."""
        size = min(size, self.limit)
        while not self.try_take(size):
            await asyncio.sleep(0.05)
        return size

    def give(self, size: int) -> None:
        self.used -= size


_budget: Budget | None = None


def budget() -> Budget:
    global _budget
    if _budget is None:
        _budget = Budget(pipeline_hold_bytes())
    return _budget


class Altered(Exception):
    """The stored bytes are not the bytes that were scanned or uploaded. Carries no content."""


@dataclass
class _Held:
    data: bytes
    taken: int


class _Files:
    """The whole files one job holds in memory, and the object versions it read them from."""

    def __init__(self, ctx: JobContext, services: PipelineServices) -> None:
        self.ctx, self.services = ctx, services
        self.held: dict[uuid.UUID, _Held] = {}
        self.pins: dict[str, str | None] = {}

    def drop(self, document_id: uuid.UUID) -> None:
        if (found := self.held.pop(document_id, None)) is not None:
            budget().give(found.taken)

    def close(self) -> None:
        for document_id in list(self.held):
            self.drop(document_id)

    async def scan(self, doc: repo.IngestDocument) -> tuple[ScanResult, str, int, int]:
        """The file streamed to the scanner: its verdict, SHA-256, length and part count. The bytes are kept if the
        verdict is clean and they fit the budget without waiting."""
        digest, size, parts = hashlib.sha256(), 0, 0
        kept: list[bytes] = []
        taken, holding = 0, True

        async def counted() -> AsyncIterator[bytes]:
            nonlocal size, parts, taken, holding
            async for chunk in stored_chunks(self.ctx, self.services, doc.storage_path, self.pins):
                digest.update(chunk)
                size, parts = size + len(chunk), parts + 1
                if holding and budget().try_take(len(chunk)):
                    taken += len(chunk)
                    kept.append(chunk)
                elif holding:
                    holding = False
                    kept.clear()
                    budget().give(taken)
                    taken = 0
                yield chunk

        try:
            result = await self.services.scanner.scan(counted())
            if result.clean and holding:
                self.drop(doc.id)
                self.held[doc.id] = _Held(b"".join(kept), taken)
                taken = 0
        finally:
            kept.clear()
            budget().give(taken)
        return result, digest.hexdigest(), size, parts

    async def load(self, doc: repo.IngestDocument) -> bytes:
        """The file's bytes: the held ones, or read again and checked against what was scanned. One mismatch is
        scanned and read once more; a second raises `Altered`."""
        if (found := self.held.get(doc.id)) is not None:
            return found.data
        taken = min(doc.scanned_size or 0, budget().limit)
        if not budget().try_take(taken):
            self.close()  # nothing of the budget is held while waiting for it
            taken = await budget().take(taken)
        try:
            expected = (doc.scanned_sha256 or doc.sha256, doc.scanned_size)
            for attempt in (1, 2):
                chunks = [c async for c in stored_chunks(self.ctx, self.services, doc.storage_path, self.pins)]
                data = b"".join(chunks)
                if await asyncio.to_thread(_same, data, *expected) and (doc.parts is None or len(chunks) == doc.parts):
                    self.held[doc.id] = _Held(data, taken)
                    return data
                if attempt == 2:
                    break
                self.pins.clear()  # the pinned version is the one that did not match
                result, digest, size, _ = await self.scan(doc)
                if not result.clean or (doc.sha256 is not None and digest != doc.sha256):
                    break
                expected = (digest, size)
                if doc.id in self.held:  # the new scan kept the bytes it saw
                    budget().give(taken)
                    return self.held[doc.id].data
            raise Altered
        except BaseException:
            if doc.id not in self.held:
                budget().give(taken)
            raise


def _same(data: bytes, sha256: str | None, size: int | None) -> bool:
    if size is not None and len(data) != size:
        return False
    return sha256 is None or hmac.compare_digest(hashlib.sha256(data).hexdigest(), sha256)


async def stored_chunks(
    ctx: JobContext, services: PipelineServices, prefix: str, pins: dict[str, str | None]
) -> AsyncIterator[bytes]:
    """A stored document's opened chunks, one at a time, each from the object version first read for it."""
    for path in sorted(await services.storage.list(prefix)):
        blob, pins[path] = await services.storage.get_pinned(path, version=pins.get(path))
        async with ctx.transaction() as conn:
            opened = await services.crypto.decrypt(conn, ctx.case_id, blob, purpose=path)
        del blob
        yield opened


async def draw(page_pdf: bytes, rotation: int = 0) -> Pictures:
    return await parser_calls.run(parsing.pictures, page_pdf, rotation)


# --- the scan -----------------------------------------------------------------------------------------------------


async def leave_records(
    ctx: JobContext, services: PipelineServices, waiting: list[repo.Document]
) -> list[repo.Document]:
    """`scan_document` with the flag on: records files are left for the bundle job, which scans and cuts them in one
    pass; the job is queued unless one is already waiting. Returns the other files, to be scanned now."""
    async with ctx.transaction() as conn:
        records = {d.id for d in await repo.unscanned_records(conn, ctx.case_id)}
        if records and not await repo.bundle_queued(conn, ctx.case_id):
            await services.registry.enqueue(conn, ctx.case_id, PROCESS_BUNDLE)
    return [d for d in waiting if d.id not in records]


async def _scan_records(ctx: JobContext, files: _Files) -> None:
    async with ctx.transaction() as conn:
        waiting = await repo.unscanned_records(conn, ctx.case_id)
        if waiting:
            await set_processing_state(conn, ctx.case_id, "security_check")
    for doc in waiting:
        altered = False
        try:
            result, digest, size, parts = await files.scan(doc)
        except ScanOverLimits:
            result, digest, size, parts = ScanResult(False, OVER_LIMIT), None, None, 0
        except ScanUnavailable:
            log.warning("virus scanner unreachable; the document stays unscanned")  # fail closed (F42)
            raise
        if result.clean:
            altered = (doc.sha256 is not None and digest != doc.sha256) or (
                doc.parts is not None and parts != doc.parts
            )
        async with ctx.transaction() as conn:
            added = await repo.record_scan(
                conn, ctx.case_id, doc.id, result.clean, result.signature, sha256=digest, size=size
            )
            if added and not result.clean:
                await audit.record(conn, action="document.infected", target=f"document:{doc.id}", case_id=ctx.case_id)
            if altered:
                log.warning("document bytes differ from the upload; the document is not opened")
                await repo.mark_unopened(conn, ctx.case_id, doc.id, "altered")
        if altered:
            files.drop(doc.id)


# --- numbering ----------------------------------------------------------------------------------------------------


async def _refuse(ctx: JobContext, document_id: uuid.UUID, signature: str) -> None:
    async with ctx.transaction() as conn:
        await repo.refuse_scan(conn, document_id, signature)
        await audit.record(conn, action="document.infected", target=f"document:{document_id}", case_id=ctx.case_id)


async def _count(data: bytes, limits: convert.Limits) -> tuple[int, int | None]:
    """A PDF's page count and the count it states itself, read from memory in a sandbox child."""
    base = sandbox_settings().timeout_seconds
    timeout = parser_calls.count_timeout(len(data), base)
    with sandbox.memory_file(data) as path:
        count = await parser_calls.run(
            parsing.count_pages, path, limits.max_document_pages, timeout=timeout if timeout > base else None
        )
        return count, await parser_calls.run(parsing.declared_pages, path)


async def _member(
    ctx: JobContext, services: PipelineServices, member: convert.Member, limits: convert.Limits
) -> tuple[ScanResult, str]:
    """A file found inside another is scanned on its own before anything opens it (ADR 0050). An archive that may
    not be opened, and a kind we cannot page, are not clean either."""

    async def one() -> AsyncIterator[bytes]:
        yield member.data

    try:
        result = await services.scanner.scan(one())
    except ScanOverLimits:
        result = ScanResult(False, OVER_LIMIT)
    if not result.clean:
        return result, convert.UNKNOWN
    media = convert.sniff(member.data, member.filename)
    if media == convert.ZIP:
        refusal = await parser_calls.run(parsing.archive_refusal, member.data, limits)
        if refusal:
            return ScanResult(False, refusal), media
    elif media not in convert.PAGED:
        return ScanResult(False, UNSUPPORTED), media
    return result, media


async def _add_members(
    ctx: JobContext,
    services: PipelineServices,
    doc: repo.IngestDocument,
    members: list[convert.Member],
    limits: convert.Limits,
) -> bool:
    """The files inside an email or a zip become documents of their own (F36). False when they are too deep or too
    many for the upload they came from: the file is then kept whole."""
    async with ctx.transaction() as conn:
        if await repo.part_depth(conn, doc.id) >= limits.max_depth:
            return False
        root = await repo.lock_upload_root(conn, doc.id)
        files, size = await repo.unpacked_so_far(conn, root, doc.id)
        if files + len(members) > limits.max_members or size + sum(len(m.data) for m in members) > limits.max_bytes:
            return False
    checked = [await _member(ctx, services, m, limits) for m in members]  # no connection held while scanning
    async with ctx.transaction() as conn:
        for n, (member, (result, media)) in enumerate(zip(members, checked, strict=True), start=1):
            child = uuid.uuid4()
            prefix = paths.part_prefix(ctx.case_id, child)
            sha256 = hashlib.sha256(member.data).hexdigest()
            made = await repo.add_part(
                conn,
                ctx.case_id,
                doc.id,
                n,
                document_id=child,
                filename=member.filename,
                media_type=media,
                sha256=sha256,
                storage_path=prefix,
                size=len(member.data),
                clean=result.clean,
                signature=result.signature,
                scanned_sha256=sha256,
            )
            if not made:
                continue
            path = f"{prefix}/{PART_OBJECT}"
            await services.storage.put(
                path, await services.crypto.encrypt(conn, ctx.case_id, member.data, purpose=path)
            )
            if result.signature == UNSUPPORTED:  # never opened, still listed
                await repo.add_exhibit(
                    conn,
                    ctx.case_id,
                    child,
                    media_type=media,
                    size=len(member.data),
                    sha256=sha256,
                    storage_path=prefix,
                )
            elif not result.clean:
                await audit.record(conn, action="document.infected", target=f"document:{child}", case_id=ctx.case_id)
    return True


async def _number(ctx: JobContext, services: PipelineServices, files: _Files, limits: convert.Limits) -> None:
    """Every file waiting (and every file found inside one) is counted and given its page numbers, in file order,
    before any page is drawn."""
    while True:
        async with ctx.transaction() as conn:
            waiting = [d for d in await repo.ingest_documents(conn, ctx.case_id) if d.first_page_no is None]
        if not waiting:
            return
        for doc in waiting:
            try:
                await _number_one(ctx, services, files, doc, limits)
            except (pikepdf.PasswordError, pikepdf.PdfError) as error:  # F2: this file stops
                log.warning("document could not be opened: %s", type(error).__name__)
                await _unopened(ctx, doc.id, "locked" if isinstance(error, pikepdf.PasswordError) else "damaged")
            except sandbox.SandboxError as error:  # DP-09
                if not parser_calls.is_input_fault(error):
                    raise
                log.warning("document could not be opened: sandbox %s", error.code)
                await _unopened(ctx, doc.id, "damaged")
            except parsing.TooManyPages:  # DP-04
                await _unopened(ctx, doc.id, "too_many_pages")
            except Altered:
                log.warning("document bytes differ from the scan; the document is not opened")
                await _unopened(ctx, doc.id, "altered")


async def _unopened(ctx: JobContext, document_id: uuid.UUID, reason: str) -> None:
    async with ctx.transaction() as conn:
        await repo.mark_unopened(conn, ctx.case_id, document_id, reason)


async def _number_one(
    ctx: JobContext,
    services: PipelineServices,
    files: _Files,
    doc: repo.IngestDocument,
    limits: convert.Limits,
) -> None:
    data = await files.load(doc)
    media = await asyncio.to_thread(convert.sniff, data)
    count, declared, exhibit = 0, None, False
    if media == convert.PDF:
        count, declared = await _count(data, limits)
    else:
        if media == convert.ZIP:
            refusal = await parser_calls.run(parsing.archive_refusal, data, limits)
            if refusal:
                await _refuse(ctx, doc.id, refusal)
                return
        if media != convert.ZIP and len(data) > limits.max_convert_bytes:
            exhibit = True  # too big to convert: kept as it is
        else:
            found = await parser_calls.run(parsing.unpack, data, doc.filename, limits)
            media, exhibit = found.media_type, found.exhibit
            if found.members and not await _add_members(ctx, services, doc, found.members, limits):
                exhibit = True
            elif found.pdf is not None:
                count = (await _count(found.pdf, limits))[0]
    async with ctx.transaction() as conn:
        if exhibit:
            await repo.add_exhibit(
                conn,
                ctx.case_id,
                doc.id,
                media_type=media,
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                storage_path=doc.storage_path,
            )
            count = 0
        await repo.set_media_type(conn, doc.id, media)
        if declared is not None:
            await repo.set_pages_declared(conn, doc.id, declared)
        await repo.lock_bundle_numbering(conn, ctx.case_id)
        if count and await repo.last_page_no(conn, ctx.case_id) + count > limits.max_bundle_pages:
            await repo.mark_unopened(conn, ctx.case_id, doc.id, "too_many_pages")
        elif count:
            await repo.reserve_pages(conn, ctx.case_id, doc.id, count)
        else:
            await repo.add_pages(conn, ctx.case_id, doc.id, 0)  # nothing to draw
    if not count:
        files.drop(doc.id)


# --- the pages ----------------------------------------------------------------------------------------------------


class _Pass:
    """One job's drawing: what is left to do, and when the first and last pages were stored."""

    def __init__(self, ctx: JobContext, services: PipelineServices, total: int) -> None:
        self.ctx, self.services, self.total = ctx, services, total
        self.done = 0
        self.timeouts = 0
        self.opened = False
        self.started = time.perf_counter()
        self.uploads = asyncio.Semaphore(UPLOADS)

    async def cut(self, path: str, document_id: uuid.UUID, window: list[int]) -> dict[int, bytes]:
        """The window's pages as one-page PDFs; a page missing from the answer could not be cut."""
        if self.timeouts >= MAX_TIMED_OUT_CUTS:
            return {}
        try:
            return dict(zip(window, await sandbox.run(parsing.cut_pages, path, window), strict=True))
        except sandbox.SandboxError as error:
            if not parser_calls.is_input_fault(error):
                raise
            await self._spent(document_id, error)
        found: dict[int, bytes] = {}
        for index in window:  # one of them is the trouble: each alone
            if self.timeouts >= MAX_TIMED_OUT_CUTS:
                break
            try:
                found[index] = (await sandbox.run(parsing.cut_pages, path, [index]))[0]
            except sandbox.SandboxError as error:
                if not parser_calls.is_input_fault(error):
                    raise
                await self._spent(document_id, error)
        return found

    async def _spent(self, document_id: uuid.UUID, error: sandbox.SandboxError) -> None:
        if error.code != "timed_out":
            return
        self.timeouts += 1
        if self.timeouts == MAX_TIMED_OUT_CUTS:
            async with self.ctx.transaction() as conn:
                await repo.mark_damaged(conn, document_id)

    async def _drawn(self, page_pdf: bytes | None, rotation: int) -> Pictures | None:
        if page_pdf is None:
            return None
        args = (page_pdf, rotation) if rotation else (page_pdf,)
        try:
            return await draw(*args)
        except sandbox.SandboxError as error:
            if not parser_calls.is_input_fault(error):
                raise
            log.warning("page could not be cut or pictured: %s", error.code)
            return None

    async def _put(self, path: str, blob: bytes) -> None:
        async with self.uploads:
            await self.services.storage.put(path, blob)

    async def window(self, path: str, pages: list[repo.PageRow], new: bool) -> None:
        """Cut, draw, seal and store one window, then write its rows in one transaction."""
        ctx, services = self.ctx, self.services
        cut = await self.cut(path, pages[0].document_id, [p.source_index for p in pages])
        pictures = await _all([self._drawn(cut.get(p.source_index), p.rotation) for p in pages])
        plain: list[tuple[str, bytes]] = []
        stored: dict[uuid.UUID, tuple[str, str]] = {}  # page -> image path, page file hash
        for page, drawn in zip(pages, pictures, strict=True):
            if drawn is None:
                continue
            page_pdf = cut[page.source_index]
            image = paths.page_image_path(ctx.case_id, page.id)
            stored[page.id] = (image, hashlib.sha256(page_pdf).hexdigest())
            plain += [
                (paths.page_pdf_path(ctx.case_id, page.id), page_pdf),
                (paths.thumbnail_path(ctx.case_id, page.id), drawn.thumbnail),
                (image, drawn.image),
            ]
        async with ctx.transaction() as conn:
            sealed = [(p, await services.crypto.encrypt(conn, ctx.case_id, d, purpose=p)) for p, d in plain]
        del plain, cut, pictures
        await _all([self._put(p, blob) for p, blob in sealed])
        del sealed
        async with ctx.transaction() as conn:
            fresh: list[uuid.UUID] = []
            for page in pages:
                image_path, sha256 = stored.get(page.id, (None, None))
                if not new:
                    if image_path is None:
                        await repo.mark_lost(conn, page.id)
                    else:
                        await repo.set_image(conn, page.id, image_path, sha256)
                    continue
                if not await repo.insert_page(conn, ctx.case_id, page, image_path=image_path, content_sha256=sha256):
                    continue
                if image_path is None:
                    await advance_page(conn, page.id, "failed", "ocr_failed")
                else:
                    fresh.append(page.id)
            if fresh:
                await repo.record_new_pages(conn, fresh)
            if stored and not self.opened:  # the case opens at its first cut page
                await set_processing_state(conn, ctx.case_id, "pages_available")
                await repo.activate_case(conn, ctx.case_id)
        if stored:
            self._timed()
            self.opened = True
        self.done += len(pages)
        await ctx.progress(min(30, 30 * self.done // max(self.total, 1)), step="split", monotone=True)

    def _timed(self) -> None:
        if (run := steplog.current()) is None:
            return
        elapsed = int((time.perf_counter() - self.started) * 1000)
        if run.first_page_ms is None:
            run.first_page_ms = elapsed
        run.last_page_ms = elapsed


async def _all[T](work: list[Awaitable[T]]) -> list[T]:
    """`gather` that cancels and waits for the rest when one fails, and raises that one's own exception."""
    tasks = [asyncio.ensure_future(w) for w in work]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.gather(*tasks, return_exceptions=True)


async def _draw_document(
    job: _Pass, data: bytes, filename: str, pages: list[repo.PageRow], new: bool, limits: convert.Limits, stop: Stop
) -> bool:
    """The document's pages, a few windows at a time. False if the job was asked to stop."""
    if await asyncio.to_thread(convert.sniff, data) != convert.PDF:  # a Word file, an email, a picture
        found = await parser_calls.run(parsing.unpack, data, filename, limits)
        assert found.pdf is not None
        data = found.pdf
    room = asyncio.Semaphore(WINDOWS_IN_FLIGHT)
    running: set[asyncio.Task[None]] = set()
    stopped = False
    with sandbox.memory_file(data) as path:
        try:
            for at in range(0, len(pages), WINDOW):
                await room.acquire()
                for task in [t for t in running if t.done()]:
                    running.discard(task)
                    task.result()  # a failed window stops the pass
                if await stop():
                    stopped = True
                    break
                task = asyncio.create_task(job.window(path, pages[at : at + WINDOW], new))
                task.add_done_callback(lambda _: room.release())
                running.add(task)
            await _all(list(running))
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
    return not stopped


async def _draw(ctx: JobContext, services: PipelineServices, files: _Files, limits: convert.Limits, stop: Stop) -> None:
    async with ctx.transaction() as conn:
        numbered = [d for d in await repo.ingest_documents(conn, ctx.case_id) if d.first_page_no is not None]
        # pages already made that are to be drawn again (turned, or read again); a lost page is not retried here
        again = await repo.pages_to_redraw(conn, ctx.case_id)
        todo: list[tuple[repo.IngestDocument, list[repo.PageRow], bool]] = []
        for doc in numbered:
            made = await repo.made_pages(conn, doc.id)
            assert doc.first_page_no is not None
            rows = [
                repo.PageRow(uuid.uuid5(doc.id, str(i)), doc.id, doc.first_page_no + i, i)
                for i in range(doc.pages)
                if i not in made
            ]
            todo.append((doc, rows, True))
        for document_id in dict.fromkeys(p.document_id for p in again):
            rows = [p for p in again if p.document_id == document_id]
            todo.append((await repo.ingest_document(conn, document_id), rows, False))
    job = _Pass(ctx, services, sum(len(rows) for _, rows, _ in todo))
    for doc, rows, new in todo:
        job.timeouts = 0  # the limit on timed-out cuts is each document's own
        if rows:
            try:
                data = await files.load(doc)
            except Altered:
                log.warning("document bytes differ from the scan; the document is not opened")
                await _unopened(ctx, doc.id, "altered")
                continue
            if not await _draw_document(job, data, doc.filename, rows, new, limits, stop):
                return
        files.drop(doc.id)
        if new:
            async with ctx.transaction() as conn:
                await repo.mark_split(conn, doc.id)
                replaced = await repo.link_replacements(conn, ctx.case_id)
                await repo.link_splits(conn, ctx.case_id)
                if replaced:
                    await focus_job.queue_scoring_with(conn, ctx.case_id)


async def split(ctx: JobContext, services: PipelineServices, limits: convert.Limits, stop: Stop) -> None:
    """The split step with the flag on: scan what is not scanned, number every page, then draw them."""
    files = _Files(ctx, services)
    try:
        await _scan_records(ctx, files)
        await _number(ctx, services, files, limits)
        await _draw(ctx, services, files, limits, stop)
    finally:
        files.close()
