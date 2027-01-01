"""The one pass from a clean scan to page files (ADR 0050 section 1; `PIPELINE_PROGRESSIVE_READY`).

A records file is sent to the scanner while its SHA-256 and length are counted, and kept in memory when it fits the
process's shared `Budget`. Nothing opens it before a clean verdict. Every file is then numbered (file order, page
order within a file) before any page is drawn, and the pages are cut, drawn, sealed and stored a window at a time,
straight from memory; only what does not fit the memory limit goes to a private scratch file, removed after use. A
page's row is written only once its three files are stored, so the case opens at its first row and a job that stops
part-way carries on from the last window. Page ids come from the document and page index, so files left by a stopped
window are written again, not orphaned.

A read after the scan must give the same bytes (SHA-256 and length); if not, the file is scanned once more and then
listed as altered, or, if that scan finds something, blocked with any pages already made hidden. Work begun here is
finished here even if the flag is turned off. Logs carry codes and counts only (rule 6).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import logging
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from psycopg import AsyncConnection

from app.core import audit, case_files, sandbox
from app.core.config import pipeline_hold_bytes, sandbox_settings
from app.core.contracts.page_states import (
    ProcessingState,
    advance_page,
    lock_bundle_revisions,
    set_processing_state,
)
from app.core.contracts.pipeline import PROCESS_BUNDLE
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.core.pdf import is_pdf
from app.core.scan import ScanOverLimits, ScanResult, ScanUnavailable
from app.features.pipeline import convert, focus_job, parser_calls, parsing, paths, repo, steplog
from app.features.pipeline.render import Pictures
from app.features.pipeline.shared import (
    MAX_TIMED_OUT_CUTS,
    PART_OBJECT,
    Stop,
    bounded,
    cut_window,
    first_version,
    recut,
    seal_all,
    within_upload_budget,
)
from app.features.pipeline.shared import (
    Altered as Altered,
)
from app.features.pipeline.shared import (
    stored_chunks as stored_chunks,
)
from app.features.pipeline.wiring import PipelineServices

WINDOW = 16  # pages cut in one sandbox call, drawn and stored together
WINDOWS_IN_FLIGHT = 2  # windows whose pages are in memory at once
UPLOADS = 20  # page files being written to storage at once, per window
MEMBER_CHUNK = 8 * 1024 * 1024  # a file found inside another is stored in objects no bigger than this
BLOCK = 1024 * 1024  # read at a time from a scratch file
OVER_LIMIT = "Scanner-Limit-Exceeded"
UNSUPPORTED = "Unsupported-Attachment"  # a reason kept on a clean scan: nothing was found, we cannot page it
# processing states in the order the one pass reaches them; it never moves a case backwards
PROGRESS = (
    "uploading", "security_check", "pages_available", "reading", "extracting", "checking", "ready", "attention_needed",
)  # fmt: skip
log = logging.getLogger(__name__)

# set by the bundle job when, with the flag off, this case still has work the one pass must finish
ONE_PASS: contextvars.ContextVar[bool] = contextvars.ContextVar("pipeline_one_pass", default=False)


class Budget:
    """Bytes of whole files one process may hold, shared by every job in it. `take` waits, first asking each job
    that holds bytes it is not using (`spare`) to let them go."""

    def __init__(self, limit: int) -> None:
        self.limit, self.used, self.peak, self.waiting = limit, 0, 0, 0
        self.spare: set[_Files] = set()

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
        if self.try_take(size):
            return size
        self.waiting += 1
        try:
            while True:
                for files in list(self.spare):
                    files.evict()
                if self.try_take(size):
                    return size
                await asyncio.sleep(0.05)
        finally:
            self.waiting -= 1

    def give(self, size: int) -> None:
        self.used -= size


_budget: Budget | None = None


def budget() -> Budget:
    global _budget
    if _budget is None:
        _budget = Budget(pipeline_hold_bytes())
    return _budget


class Refused(Exception):
    """A later scan did not find the file clean, or it breaks its reader. `signature` is the scanner's or ours,
    never content."""

    def __init__(self, signature: str) -> None:
        super().__init__()
        self.signature = signature


class _Scratch:
    """`sandbox.MemoryFile`'s shape on a private scratch file, for bytes that do not fit the memory limit."""

    def __init__(self) -> None:
        self._made = case_files.scratch_file()
        self.path = self._made.__enter__()
        self._out = open(self.path, "wb")  # noqa: SIM115 - closed by `close`
        self._open = True

    def write(self, data: bytes) -> None:
        self._out.write(data)
        self._out.flush()

    def read(self, size: int = -1) -> bytes:
        with open(self.path, "rb") as handle:
            return handle.read(size)

    def close(self) -> None:
        if self._open:
            self._open = False
            self._out.close()
            self._made.__exit__(None, None, None)


@dataclass
class _Held:
    """One whole file, in memory (and charged to the budget) or, when it does not fit, in a scratch file."""

    file: sandbox.MemoryFile | _Scratch
    sha256: str = ""
    size: int = 0
    pdf: bool = False
    taken: int = 0

    def release(self) -> None:
        self.file.close()
        budget().give(self.taken)
        self.taken = 0

    def over_limit(self) -> bool:
        return self.size > budget().limit


def _is_pdf(chunk: bytes) -> bool:
    """By the magic bytes alone: nothing reads the file's structure before its verdict."""
    return is_pdf(chunk[:2048])


class _Turn:
    """The split's turn, which can be given up for a second scan and taken again."""

    def __init__(self, gate: asyncio.Semaphore) -> None:
        self.gate, self.held = gate, False

    async def acquire(self) -> None:
        await self.gate.acquire()
        self.held = True

    def release(self) -> None:
        if self.held:
            self.held = False
            self.gate.release()

    async def __aenter__(self) -> None:
        await self.acquire()

    async def __aexit__(self, *exc: object) -> None:
        self.release()


class _Files:
    """The whole files one job holds, and the object versions it read them from."""

    def __init__(self, ctx: JobContext, services: PipelineServices) -> None:
        self.ctx, self.services = ctx, services
        self.held: dict[uuid.UUID, _Held] = {}
        self.pins: dict[str, str | None] = {}
        self.turn: _Turn | None = None
        self._scanning: Callable[[], None] | None = None  # gives up the file now going to the scanner

    def drop(self, document_id: uuid.UUID) -> None:
        if (found := self.held.pop(document_id, None)) is not None:
            found.release()

    def close(self) -> None:
        for document_id in list(self.held):
            self.drop(document_id)

    def evict(self) -> None:
        """Someone is waiting for memory: everything held and not in use goes; it is read again when wanted."""
        self.close()
        if self._scanning is not None:
            self._scanning()

    async def scan(self, doc: repo.IngestDocument) -> tuple[ScanResult, str, int, int]:
        """The file streamed to the scanner: its verdict, SHA-256, length and part count. The bytes go into a memory
        file as they pass, and are kept if the verdict is clean, they fit the budget and nobody is waiting for it."""
        digest, size, parts = hashlib.sha256(), 0, 0
        kept = _Held(sandbox.MemoryFile())
        holding = True

        def give_up() -> None:
            nonlocal holding
            holding = False
            kept.release()

        async def counted() -> AsyncIterator[bytes]:
            nonlocal size, parts
            async for chunk in stored_chunks(self.ctx, self.services, doc.storage_path, self.pins):
                if parts == 0:
                    kept.pdf = _is_pdf(chunk)
                digest.update(chunk)
                size, parts = size + len(chunk), parts + 1
                if holding and not budget().waiting and budget().try_take(len(chunk)):
                    kept.taken += len(chunk)
                    kept.file.write(chunk)
                elif holding:
                    give_up()
                yield chunk

        keep = False
        self._scanning = give_up
        try:
            result = await self.services.scanner.scan(counted())
            if result.clean and holding:
                kept.sha256, kept.size = digest.hexdigest(), size
                self.drop(doc.id)
                self.held[doc.id] = kept
                keep = True
        finally:
            self._scanning = None
            if not keep:
                kept.release()
        return result, digest.hexdigest(), size, parts

    async def _read(self, doc: repo.IngestDocument, expected: int | None) -> tuple[_Held, int]:
        """The file read again, and its part count: into a memory file once there is room for `expected` bytes, into
        a scratch file when that can never be (or its length is unknown)."""
        digest, size, parts = hashlib.sha256(), 0, 0
        if expected is not None and expected <= budget().limit:
            if budget().try_take(expected):
                taken = expected
            else:
                self.close()  # nothing of the budget is held while waiting for it
                taken = await budget().take(expected)
            try:
                held = _Held(sandbox.MemoryFile(), taken=taken)
            except BaseException:
                budget().give(taken)
                raise
        else:
            held = _Held(_Scratch())
        try:
            async for chunk in stored_chunks(self.ctx, self.services, doc.storage_path, self.pins):
                if parts == 0:
                    held.pdf = _is_pdf(chunk)
                digest.update(chunk)
                size, parts = size + len(chunk), parts + 1
                if doc.scanned_size is not None and size > doc.scanned_size:
                    break  # longer than what was scanned: it will not match, so no more of it is held
                held.file.write(chunk)
        except BaseException:
            held.release()
            raise
        held.sha256, held.size = digest.hexdigest(), size
        return held, parts

    @contextlib.asynccontextmanager
    async def _outside_turn(self) -> AsyncIterator[None]:
        """A second scan does not make other cases wait; what this job holds is theirs if they ask."""
        if self.turn is None:
            yield
            return
        budget().spare.add(self)
        self.turn.release()
        try:
            try:
                yield
            except Exception:
                await self.turn.acquire()
                raise
            await self.turn.acquire()
        finally:
            budget().spare.discard(self)

    async def load(self, doc: repo.IngestDocument) -> _Held:
        """The file: the held one, or read again and checked against what was scanned. One mismatch is scanned and
        read once more; a second raises `Altered`, and a scan that finds something raises `Refused`."""
        if (found := self.held.get(doc.id)) is not None:
            return found
        sha256, length = doc.scanned_sha256 or doc.sha256, doc.scanned_size
        charge = doc.scanned_size if doc.scanned_size is not None else doc.stored_size
        for attempt in (1, 2):
            held, parts = await self._read(doc, charge)
            same = (length is None or held.size == length) and (doc.parts is None or parts == doc.parts)
            if same and (sha256 is None or hmac.compare_digest(held.sha256, sha256)):
                self.held[doc.id] = held
                return held
            held.release()  # given back before anything else is read
            if attempt == 2:
                break
            self.pins.clear()  # the pinned version is the one that did not match
            try:
                async with self._outside_turn():
                    result, digest, size, _ = await self.scan(doc)
            except ScanOverLimits:
                raise Refused(OVER_LIMIT) from None
            if not result.clean:
                raise Refused(result.signature or OVER_LIMIT)
            if doc.sha256 is not None and digest != doc.sha256:
                break
            sha256, length, charge = digest, size, size
            if (kept := self.held.get(doc.id)) is not None:  # the new scan kept the bytes it saw
                return kept
        raise Altered


async def draw(page_pdf: bytes, rotation: int = 0) -> Pictures:
    return await parser_calls.run(parsing.pictures, page_pdf, rotation)


# --- the scan -----------------------------------------------------------------------------------------------------


async def leave_records(
    ctx: JobContext, services: PipelineServices, waiting: list[repo.Document], flag: bool
) -> list[repo.Document]:
    """`scan_document`: with the flag on, records files are left for the bundle job, which scans and cuts them in one
    pass (with it off, only those already left); the job is queued unless one is already waiting. Returns the other
    files, to be scanned now."""
    async with ctx.transaction() as conn:
        records = {d.id for d in await repo.unscanned_records(conn, ctx.case_id)}
        if flag:
            await repo.leave_for_one_pass(conn, list(records))
        else:
            records &= await repo.left_for_one_pass(conn, ctx.case_id)
        if records and not await repo.bundle_queued(conn, ctx.case_id):
            await services.registry.enqueue(conn, ctx.case_id, PROCESS_BUNDLE)
    return [d for d in waiting if d.id not in records]


async def pending(ctx: JobContext) -> bool:
    async with ctx.transaction() as conn:
        return await repo.one_pass_pending(conn, ctx.case_id)


async def _check(stop: Stop) -> None:
    if await stop():
        raise ProcessingPaused("cancelled")


async def _advance(conn: AsyncConnection, case_id: uuid.UUID, state: ProcessingState) -> None:
    """Sets the state unless the case is already there or further on. `attention_needed` on a case with no page is
    where this pass leaves a case whose files were all refused, so a new file moves it on again."""
    current, _ = await repo.case_progress(conn, case_id)
    if current == "attention_needed" and not await repo.has_cut_page(conn, case_id):
        current = "uploading"
    if current is None or PROGRESS.index(state) > PROGRESS.index(current):
        await set_processing_state(conn, case_id, state)


async def _scan_records(ctx: JobContext, files: _Files, tracked: bool, stop: Stop) -> None:
    async with ctx.transaction() as conn:
        waiting = await repo.unscanned_records(conn, ctx.case_id)
        if waiting and tracked:
            await _advance(conn, ctx.case_id, "security_check")
    for doc in waiting:
        await _check(stop)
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
            await lock_bundle_revisions(conn)
            await repo.lock_document(conn, doc.id)
            added = await repo.record_scan(
                conn, ctx.case_id, doc.id, result.clean, result.signature, sha256=digest, size=size, worse_wins=True
            )
            if added and not result.clean:
                await repo.hide_pages(conn, doc.id)  # a clean verdict may have let pages be made
                await audit.record(conn, action="document.infected", target=f"document:{doc.id}", case_id=ctx.case_id)
            if altered:
                log.warning("document bytes differ from the upload; the document is not opened")
                await repo.mark_unopened(conn, ctx.case_id, doc.id, "altered")
        if altered:
            files.drop(doc.id)


# --- numbering ----------------------------------------------------------------------------------------------------


async def _refuse(ctx: JobContext, document_id: uuid.UUID, signature: str) -> None:
    """The file is not clean after all: nothing more is made of it and none of its pages is shown."""
    async with ctx.transaction() as conn:
        await lock_bundle_revisions(conn)
        await repo.lock_document(conn, document_id)
        await repo.refuse_scan(conn, document_id, signature)
        await repo.hide_pages(conn, document_id)
        await audit.record(conn, action="document.infected", target=f"document:{document_id}", case_id=ctx.case_id)


async def _count(path: str, size: int, limits: convert.Limits) -> tuple[int, int | None]:
    """A PDF's page count and the count it states itself, read from its memory file in a sandbox child."""
    base = sandbox_settings().timeout_seconds
    timeout = parser_calls.count_timeout(size, base)
    count = await parser_calls.run(
        parsing.count_pages, path, limits.max_document_pages, timeout=timeout if timeout > base else None
    )
    return count, await parser_calls.run(parsing.declared_pages, path)


@dataclass
class _Part:
    """A file found inside another: its bytes, or (too big to hold) a scratch file with them."""

    filename: str
    size: int
    data: bytes | None = None
    path: str | None = None

    async def chunks(self, size: int) -> AsyncIterator[bytes]:
        if self.data is not None:
            for at in range(0, len(self.data), size):
                yield self.data[at : at + size]
            return
        assert self.path is not None
        with open(self.path, "rb") as handle:
            while block := await asyncio.to_thread(handle.read, size):
                yield block


async def _sniffed(path: str, filename: str) -> str | None:
    """The kind of the file at `path`, read from its start (a zip's names from its directory); None when reading
    those breaks the reader."""
    try:
        return await asyncio.to_thread(convert.sniff_path, Path(path), filename)
    except (MemoryError, OSError):  # the system's fault, not the file's: the job is retried
        raise
    except Exception:  # noqa: BLE001 - such a file is refused, and the job goes on
        return None


async def _member(
    ctx: JobContext, services: PipelineServices, part: _Part, limits: convert.Limits
) -> tuple[ScanResult, str]:
    """A file found inside another is scanned on its own before anything opens it (ADR 0050). An archive that may
    not be opened, and a kind we cannot page, are not clean either."""
    try:
        result = await services.scanner.scan(part.chunks(BLOCK))
    except ScanOverLimits:
        result = ScanResult(False, OVER_LIMIT)
    if not result.clean:
        return result, convert.UNKNOWN
    if part.data is None:
        assert part.path is not None
        media = await _sniffed(part.path, part.filename)
    else:
        try:
            media = convert.sniff(part.data, part.filename)
        except (MemoryError, OSError):
            raise
        except Exception:  # noqa: BLE001 - as `_sniffed`
            media = None
    if media is None:
        return ScanResult(False, parsing.UNREADABLE_ARCHIVE), convert.UNKNOWN
    if media == convert.ZIP:
        source = part.data if part.data is not None else part.path
        refusal = await parser_calls.run(parsing.archive_refusal, source, limits)
        if refusal:
            return ScanResult(False, refusal), media
    elif media not in convert.PAGED:
        return ScanResult(True, UNSUPPORTED), media  # never opened further; listed as an exhibit
    return result, media


async def _store(ctx: JobContext, services: PipelineServices, child: uuid.UUID, part: _Part) -> str:
    """Seals and stores a file found inside another, a chunk at a time; returns its SHA-256."""
    prefix = paths.part_prefix(ctx.case_id, child)
    digest, number = hashlib.sha256(), 0
    async for chunk in part.chunks(MEMBER_CHUNK):
        digest.update(chunk)
        name = PART_OBJECT if part.size <= MEMBER_CHUNK else f"{PART_OBJECT}-{number:05d}"
        ((path, blob),) = await seal_all(ctx, services, [(f"{prefix}/{name}", chunk)])
        await services.storage.put(path, blob)
        number += 1
    if not number:  # an empty file still has its object
        ((path, blob),) = await seal_all(ctx, services, [(f"{prefix}/{PART_OBJECT}", b"")])
        await services.storage.put(path, blob)
    return digest.hexdigest()


async def _zip_parts(path: str, found: list[tuple[int, str, int]]) -> AsyncIterator[_Part]:
    """A zip's files, one at a time: in memory when there is room for it, else through a scratch file."""
    for index, name, size in found:
        if budget().try_take(size):
            try:
                yield _Part(name, size, data=await parser_calls.run(parsing.zip_member, path, index))
            finally:
                budget().give(size)
        else:
            out = _Scratch()
            try:
                await parser_calls.run(parsing.zip_member_to, path, index, out.path)
                yield _Part(name, size, path=out.path)
            finally:
                out.close()


async def _listed(parts: list[_Part]) -> AsyncIterator[_Part]:
    for part in parts:
        yield part


async def _add_members(
    ctx: JobContext,
    services: PipelineServices,
    doc: repo.IngestDocument,
    count: int,
    size: int,
    parts: AsyncIterator[_Part],
    limits: convert.Limits,
) -> bool:
    """The files inside an email or a zip become documents of their own (F36). False when they are too deep or too
    many for the upload they came from: the file is then kept whole."""
    async with ctx.transaction() as conn:
        if await repo.part_depth(conn, doc.id) >= limits.max_depth:
            return False
        if not await within_upload_budget(conn, limits, doc.id, count, size):
            return False
    # Ids come from the parent and the member's place, and each file is stored before its row is written: a crash
    # leaves nothing unrecorded, and a retry writes the same objects.
    checked: list[tuple[uuid.UUID, str, int, str, ScanResult, str]] = []
    async with contextlib.aclosing(parts):  # type: ignore[type-var]
        n = 0
        async for part in parts:  # no connection held while scanning
            n += 1
            child = uuid.uuid5(doc.id, str(n))
            result, media = await _member(ctx, services, part, limits)
            sha256 = await _store(ctx, services, child, part)
            checked.append((child, part.filename, part.size, sha256, result, media))
            del part  # its bytes go before the next one is loaded: the charge for them is given back then
    async with ctx.transaction() as conn:
        for n, (child, filename, part_size, sha256, result, media) in enumerate(checked, start=1):
            made = await repo.add_part(
                conn,
                ctx.case_id,
                doc.id,
                n,
                document_id=child,
                filename=filename,
                media_type=media,
                sha256=sha256,
                storage_path=paths.part_prefix(ctx.case_id, child),
                size=part_size,
                clean=result.clean,
                signature=result.signature,
                scanned=True,
            )
            if made and not result.clean:
                await audit.record(conn, action="document.infected", target=f"document:{child}", case_id=ctx.case_id)
    return True


@dataclass
class _Converted:
    """What a Word file, email or picture turns into: its own pages (path and size) and the files inside it."""

    media_type: str
    exhibit: bool
    pdf: tuple[str, int] | None
    members: list[_Part]


@contextlib.asynccontextmanager
async def _converted(held: _Held, filename: str, limits: convert.Limits) -> AsyncIterator[_Converted]:
    """The file unpacked: in memory when the result fits beside the original, else into scratch files. The file is
    read by the child from its path, so no second copy of it is made here."""
    reserved = held.size
    if budget().try_take(reserved):
        # the result's size is known only once it is here, so all that is free is charged first, as its bound
        if budget().try_take(free := budget().limit - budget().used):
            reserved += free
        pages = None
        try:
            pages = sandbox.MemoryFile()
            found = await parser_calls.run(parsing.unpack_at, held.file.path, filename, limits)
            size = len(found.pdf or b"") + sum(len(m.data) for m in found.members)
            if size <= reserved or budget().try_take(size - reserved):
                budget().give(max(reserved - size, 0))
                reserved = size
                pdf = None
                if found.pdf is not None:
                    pages.write(found.pdf)
                    pdf = (pages.path, len(found.pdf))
                members = [_Part(m.filename, len(m.data), data=m.data) for m in found.members]
                media, exhibit = found.media_type, found.exhibit
                del found
                yield _Converted(media, exhibit, pdf, members)
                return
            del found
        finally:
            if pages is not None:
                pages.close()
            budget().give(reserved)
    probe = _Scratch()  # the private scratch directory is this file's parent
    out = Path(tempfile.mkdtemp(prefix="unpack-", dir=Path(probe.path).parent))
    try:
        unpacked = await parser_calls.run(parsing.unpack_file, held.file.path, filename, limits, str(out))
        yield _Converted(
            unpacked.media_type,
            unpacked.exhibit,
            None if unpacked.pdf_path is None else (unpacked.pdf_path, Path(unpacked.pdf_path).stat().st_size),
            [_Part(m.filename, m.size, path=m.path) for m in unpacked.members],
        )
    finally:
        shutil.rmtree(out, ignore_errors=True)
        probe.close()


async def _number(
    ctx: JobContext, services: PipelineServices, files: _Files, limits: convert.Limits, stop: Stop
) -> None:
    """Every file waiting (and every file found inside one) is counted and given its page numbers, in file order,
    before any page is drawn."""
    while True:
        async with ctx.transaction() as conn:
            waiting = [d for d in await repo.ingest_documents(conn, ctx.case_id) if d.first_page_no is None]
        if not waiting:
            return
        for doc in waiting:
            await _check(stop)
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
                files.drop(doc.id)
            except Refused as refused:
                await _refuse(ctx, doc.id, refused.signature)
                files.drop(doc.id)


async def _unopened(ctx: JobContext, document_id: uuid.UUID, reason: str) -> None:
    async with ctx.transaction() as conn:
        await lock_bundle_revisions(conn)
        await repo.lock_document(conn, document_id)
        await repo.mark_unopened(conn, ctx.case_id, document_id, reason)


async def _number_one(
    ctx: JobContext,
    services: PipelineServices,
    files: _Files,
    doc: repo.IngestDocument,
    limits: convert.Limits,
) -> None:
    held = await files.load(doc)
    count, declared, exhibit = 0, None, False
    if held.pdf:
        media = convert.PDF
        count, declared = await _count(held.file.path, held.size, limits)
    else:
        sniffed = await _sniffed(held.file.path, doc.filename)
        if sniffed is None:
            raise Refused(parsing.UNREADABLE_ARCHIVE)
        media = sniffed
        if media == convert.ZIP:
            refusal, found = await parser_calls.run(parsing.zip_listing, held.file.path, limits)
            if refusal == "damaged":
                exhibit = True
            elif refusal:
                raise Refused(refusal)
            elif found:
                total = sum(size for _, _, size in found)
                parts = _zip_parts(held.file.path, found)
                exhibit = not await _add_members(ctx, services, doc, len(found), total, parts, limits)
        elif held.size > limits.max_convert_bytes or media not in convert.PAGED:
            exhibit = True  # too big to convert, or a kind we cannot page: kept as it is
        else:
            async with _converted(held, doc.filename, limits) as opened:
                media, exhibit = opened.media_type, opened.exhibit
                members = opened.members
                if members and not await _add_members(
                    ctx, services, doc, len(members), sum(m.size for m in members), _listed(members), limits
                ):
                    exhibit = True
                elif opened.pdf is not None:
                    count = (await _count(*opened.pdf, limits))[0]
    async with ctx.transaction() as conn:
        await lock_bundle_revisions(conn)  # the order a verdict takes them in, or one of the two could be lost
        await repo.lock_document(conn, doc.id)
        await repo.lock_bundle_numbering(conn, ctx.case_id)
        if await repo.is_numbered(conn, doc.id):  # another worker got here first: its numbers stand
            return
        if exhibit:
            await repo.add_exhibit(
                conn,
                ctx.case_id,
                doc.id,
                media_type=media,
                size=held.size,
                sha256=held.sha256,
                storage_path=doc.storage_path,
            )
            count = 0
        await repo.set_media_type(conn, doc.id, media)
        if declared is not None:
            await repo.set_pages_declared(conn, doc.id, declared)
        if count and await repo.last_page_no(conn, ctx.case_id) + count > limits.max_bundle_pages:
            await repo.mark_unopened(conn, ctx.case_id, doc.id, "too_many_pages")
        elif count:
            await repo.reserve_pages(conn, ctx.case_id, doc.id, count)
        else:
            await repo.add_pages(conn, ctx.case_id, doc.id, 0)  # nothing to draw
    if not count or held.over_limit():  # an over-limit file is not kept between its numbering and its drawing
        files.drop(doc.id)


# --- the pages ----------------------------------------------------------------------------------------------------


class _Pass:
    """One job's drawing: what is left to do, and when the first and last pages were stored. Times are from the start
    of the stage; a run that carries on another's adds that run's time and keeps its first page's."""

    def __init__(
        self,
        ctx: JobContext,
        services: PipelineServices,
        total: int,
        *,
        tracked: bool,
        prior_ms: int,
        first_ms: int | None,
        resumed: bool,
    ) -> None:
        self.ctx, self.services, self.total = ctx, services, total
        self.tracked, self.prior_ms = tracked, prior_ms
        self.know_first = first_ms is not None or not resumed  # a killed run left pages but no time: not guessed
        self.done = 0
        self.timeouts = 0
        self.opened = False
        self.refused: set[uuid.UUID] = set()  # files found unsafe while their pages were being drawn
        self.uploads = asyncio.Semaphore(UPLOADS)
        if (run := steplog.current()) is not None:
            run.first_page_ms = first_ms

    async def cut(self, path: str, document_id: uuid.UUID, window: list[int]) -> dict[int, bytes]:
        """The window's pages as one-page PDFs; a page missing from the answer could not be cut."""

        async def spent(error: sandbox.SandboxError) -> None:
            await self._spent(document_id, error)

        found, _ = await cut_window(path, window, gave_up=lambda: self.timeouts >= MAX_TIMED_OUT_CUTS, spent=spent)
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
        try:
            return await draw(page_pdf, rotation)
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
        document_id = pages[0].document_id
        if document_id in self.refused:
            return
        cut = await self.cut(path, document_id, [p.source_index for p in pages])
        pictures = await _all([self._drawn(cut.get(p.source_index), p.rotation) for p in pages])
        plain: list[tuple[str, bytes]] = []
        stored: dict[uuid.UUID, tuple[str, str]] = {}  # page -> image path, page file hash
        picture_hashes: dict[uuid.UUID, bytes] = {}
        for page, drawn in zip(pages, pictures, strict=True):
            if drawn is None:
                continue
            page_pdf = cut[page.source_index]
            image = paths.page_image_path(ctx.case_id, page.id)
            stored[page.id] = (image, hashlib.sha256(page_pdf).hexdigest())
            picture_hashes[page.id] = hashlib.sha256(drawn.image).digest()
            plain += [
                (paths.page_pdf_path(ctx.case_id, page.id), page_pdf),
                (paths.thumbnail_path(ctx.case_id, page.id), drawn.thumbnail),
                (image, drawn.image),
            ]
        sealed = await seal_all(ctx, services, plain)
        del plain, cut, pictures
        await _all([self._put(p, blob) for p, blob in sealed])
        del sealed
        unrecorded: list[str] = []
        async with ctx.transaction() as conn:
            await lock_bundle_revisions(conn)
            await repo.lock_document(conn, document_id)
            unsafe = not await repo.scan_clean(conn, document_id)  # another worker's verdict
            if unsafe and new:
                made = await repo.made_pages(conn, document_id)
                unrecorded = [
                    found(ctx.case_id, page.id)
                    for page in pages
                    if page.id in stored and page.source_index not in made
                    for found in (paths.page_pdf_path, paths.page_image_path, paths.thumbnail_path)
                ]
            fresh: list[uuid.UUID] = []
            for page in [] if unsafe else pages:
                image_path, sha256 = stored.get(page.id, (None, None))
                if not new:
                    if image_path is None:
                        await repo.mark_lost(conn, page.id)
                    else:
                        await recut(conn, page.id)
                        await repo.set_image(conn, page.id, image_path, sha256)
                        await first_version(conn, ctx, page, picture_hashes[page.id])
                    continue
                if not await repo.insert_page(conn, ctx.case_id, page, image_path=image_path, content_sha256=sha256):
                    continue
                if image_path is None:
                    await advance_page(conn, page.id, "failed", "ocr_failed")
                else:
                    await first_version(conn, ctx, page, picture_hashes[page.id])
                    fresh.append(page.id)
            if fresh:
                await repo.record_new_pages(conn, fresh)
            if fresh and not self.opened:  # the case opens at its first new cut page, never for a redraw
                if self.tracked:
                    await _advance(conn, ctx.case_id, "pages_available")
                await repo.activate_case(conn, ctx.case_id)
        if unsafe:
            self.refused.add(document_id)
            await services.storage.delete(unrecorded)  # no row names these files
            return
        if fresh:
            self.opened = True
        if stored:
            self._timed()
        self.done += len(pages)
        await ctx.progress(min(30, 30 * self.done // max(self.total, 1)), step="split", monotone=True)

    def _timed(self) -> None:
        if (run := steplog.current()) is None:
            return
        elapsed = self.prior_ms + run.elapsed_ms()
        if run.first_page_ms is None and self.know_first:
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
    job: _Pass, held: _Held, filename: str, pages: list[repo.PageRow], new: bool, limits: convert.Limits, stop: Stop
) -> None:
    """The document's pages, a few windows at a time. Asked to stop, no new window starts, those running finish and
    the job pauses `cancelled`."""
    windows = [pages[at : at + WINDOW] for at in range(0, len(pages), WINDOW)]

    async def draw_from(path: str) -> None:
        async def one(window: list[repo.PageRow]) -> None:
            await job.window(path, window, new)

        await bounded(windows, one, WINDOWS_IN_FLIGHT, stop)

    if held.pdf:
        await draw_from(held.file.path)
        return
    async with _converted(held, filename, limits) as opened:  # a Word file, an email, a picture
        assert opened.pdf is not None
        held.release()  # the original goes; its pages take its place
        await draw_from(opened.pdf[0])


async def _draw(
    ctx: JobContext,
    services: PipelineServices,
    files: _Files,
    limits: convert.Limits,
    stop: Stop,
    tracked: bool,
    resumed: bool,
) -> None:
    async with ctx.transaction() as conn:
        numbered = [d for d in await repo.ingest_documents(conn, ctx.case_id) if d.first_page_no is not None]
        # pages already made that are to be drawn again (turned, read again, or not drawn the first time)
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
        prior_ms, first_ms = await repo.earlier_split_times(conn, ctx.case_id, ctx.job_id)
    job = _Pass(
        ctx,
        services,
        sum(len(rows) for _, rows, _ in todo),
        tracked=tracked,
        prior_ms=prior_ms,
        first_ms=first_ms,
        resumed=resumed,
    )
    for doc, rows, new in todo:
        job.timeouts = 0  # the limit on timed-out cuts is each document's own
        if rows:
            await _check(stop)
            try:
                held = await files.load(doc)
            except Altered:
                log.warning("document bytes differ from the scan; the document is not opened")
                if new:
                    await _unopened(ctx, doc.id, "altered")
                else:  # it was processed before: its stored pages stay
                    async with ctx.transaction() as conn:
                        for row in rows:
                            await repo.mark_lost(conn, row.id)
                continue
            except Refused as refused:
                await _refuse(ctx, doc.id, refused.signature)
                continue
            await _draw_document(job, held, doc.filename, rows, new, limits, stop)
        files.drop(doc.id)
        if new and doc.id not in job.refused:
            async with ctx.transaction() as conn:
                await lock_bundle_revisions(conn)
                await repo.lock_document(conn, doc.id)
                await repo.mark_split(conn, doc.id)
                replaced = await repo.link_replacements(conn, ctx.case_id)
                await repo.link_splits(conn, ctx.case_id)
                if replaced:
                    await focus_job.queue_scoring_with(conn, ctx.case_id)


async def split(
    ctx: JobContext,
    services: PipelineServices,
    limits: convert.Limits,
    stop: Stop,
    turn: asyncio.Semaphore,
) -> None:
    """The split step's one pass: scan what is not scanned, then, taking the split's `turn`, number every page and
    draw them. Only a case processed this way from the start has a processing state."""
    files = _Files(ctx, services)
    files.turn = _Turn(turn)
    budget().spare.add(files)  # until its turn, what this job holds is anyone's who waits for memory
    try:
        async with ctx.transaction() as conn:
            state, has_pages = await repo.case_progress(conn, ctx.case_id)
            resumed = await repo.has_unfinished_pages(conn, ctx.case_id)
        tracked = state is not None or not has_pages
        await _scan_records(ctx, files, tracked, stop)  # outside the turn: no case waits for another's scan
        if turn.locked():
            files.close()  # nothing of the budget is held while waiting for the turn
        async with files.turn:
            budget().spare.discard(files)
            await _number(ctx, services, files, limits, stop)
            await _draw(ctx, services, files, limits, stop, tracked, resumed)
        async with ctx.transaction() as conn:
            state, _ = await repo.case_progress(conn, ctx.case_id)
            if (
                state == "security_check"
                and not await repo.has_cut_page(conn, ctx.case_id)
                and not await repo.unscanned_records(conn, ctx.case_id)
            ):  # no file could be opened, or no page of one drawn: pages that failed are listed as today
                await _advance(conn, ctx.case_id, "attention_needed")
                await repo.activate_case(conn, ctx.case_id)
    finally:
        budget().spare.discard(files)
        files.close()
