"""Slice B job: `export_transcript` builds the Word and PDF copies of the records transcript (ADR 0028).

The files hold every entry, in the pack's sections and date order, exactly as written (founder decision of
2026-11-04, ADR 0035: the expert's own copy, sent to no AI, so rule 7 does not apply), and every word the computer
read on the pages, once; a file that would drop or repeat a word is never built. It is stored sealed under the case
key and handed over once, to the person who asked
(the route in `transcript_routes`); slice H's daily run removes a copy nobody took (`EXPORT_KEEP_DAYS`).
Logs carry exception types only and never a word of the record (rule 6).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import threading
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection

from app.core import audit, deferred
from app.core.contracts.availability import evidence_for_case
from app.core.crypto import CaseCrypto, key_provider_from_env
from app.core.errors import ApiError
from app.core.hashing import sha256_hex
from app.core.jobs import JobContext, JobRegistry, registry
from app.core.packs import MergedPack, PackLibrary, default_library
from app.core.storage import CaseFileStorage, StorageError, case_prefix, storage_settings
from app.features.reader import repo, transcript, transcript_docx, transcript_layout, transcript_pdf

log = logging.getLogger(__name__)

KIND = "export_transcript"
KIND_PDF = "export_transcript_pdf"
PAGE = 200
PICTURES_AT_ONCE = 6  # full-size page pictures fetched, opened and held at the same time
# One thread for every PDF build in the process: the PDF library's fonts, with their read position, are shared, so two
# builds must never run at once, and the ones waiting hold no thread.
_PDF_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="transcript-pdf")
DOWNLOADED = "case.transcript_downloaded"
# Jobs made from this day on record the hash of what they build; a file with no recorded hash is not handed over.
HASH_RECORDED_FROM = datetime(2026, 11, 12, tzinfo=UTC)


class _Services:
    """Storage, the case keys and the packs for the job, made from the cell config on first use."""

    def __init__(self) -> None:
        self.storage: CaseFileStorage | None = None
        self.crypto: CaseCrypto | None = None
        self.packs: PackLibrary | None = None

    def get_storage(self) -> CaseFileStorage:
        if self.storage is None:
            self.storage = CaseFileStorage(storage_settings())
        return self.storage

    def get_crypto(self) -> CaseCrypto:
        if self.crypto is None:
            self.crypto = CaseCrypto(key_provider_from_env())
        return self.crypto

    def get_packs(self) -> PackLibrary:
        if self.packs is None:
            self.packs = default_library()
        return self.packs


services = _Services()


def transcript_path(case_id: uuid.UUID, job_id: uuid.UUID, fmt: str = "docx") -> str:
    return f"{case_prefix(case_id)}/exports/{job_id}/transcript.{fmt}"


async def _layout(
    ctx: JobContext, conn: AsyncConnection
) -> tuple[transcript_layout.Layout, Any, dict[int, date], transcript_layout.Coverage] | None:
    """The file's layout for the requester's job, or None for a job nobody asked for or a case gone."""
    cur = await conn.execute(
        "select 1 from app.jobs where id = %s and requested_by is not null and exists"
        " (select 1 from app.cases where id = %s and status <> 'deleted')",
        (ctx.job_id, ctx.case_id),
    )
    if await cur.fetchone() is None:
        return None
    cur = await conn.execute("select named_expert_id from app.cases where id = %s", (ctx.case_id,))
    named = (await cur.fetchone() or (None,))[0]
    codes = await repo.case_codes(conn, ctx.case_id)
    if named is None or codes is None:
        return None
    crypto, library = services.get_crypto(), services.get_packs()
    pack = library.for_case(codes)
    everything: list[transcript.TranscriptEntry] = []
    pictures: list[int] = []
    unread: list[int] = []
    picture_words: dict[int, list[str]] = {}
    while True:
        got = await transcript.entries(
            conn, crypto, library, ctx.case_id, offset=len(everything), limit=PAGE, full=True
        )
        everything += got.entries
        pictures, unread = got.picture_pages, got.unread_pages
        picture_words.update(got.picture_words)
        if not got.entries or len(everything) >= got.total:
            break
    total, set_aside = await repo.page_counts(conn, ctx.case_id)
    absent = await repo.pages_set_aside(conn, ctx.case_id)
    words_read = sum((await transcript.page_word_counts(conn, crypto, ctx.case_id)).values())  # apart from the print
    coverage = transcript_layout.Coverage(
        total_pages=total,
        with_entries=len({e.page_no for e in everything}),
        no_entries=len(pictures),
        unreadable=len(unread),
        set_aside=set_aside,
        set_aside_pages=tuple(absent),
        bundle_pages=total + set_aside,
        words_read=words_read,
        words_printed=transcript_layout.printed_words(everything, picture_words),
    )
    layout = transcript_layout.arrange(
        everything, pack, no_entry_pages=pictures, unread_pages=unread, coverage=coverage, picture_words=picture_words
    )
    letter = pack.letter_entry_kind()
    received: dict[int, date] = {}
    if letter is not None and any(e.kind == letter for e in everything):
        for ev in await evidence_for_case(conn, ctx.case_id):
            if ev.kind in ("received", "filed") and ev.date is not None:
                received[ev.page_no] = min(ev.date, received.get(ev.page_no, ev.date))
        letters = {e.page_no for e in everything if e.kind == letter}
        received = {n: d for n, d in received.items() if n in letters}
    return layout, pack, received, coverage


async def _case_label(conn: AsyncConnection, case_id: uuid.UUID) -> str | None:
    """The name the case shows to its members (never an identifier or a birth date), for the cover."""
    cur = await conn.execute("select label from app.cases where id = %s", (case_id,))
    label = (await cur.fetchone() or ("",))[0] or ""
    return str(label).strip() or None


def _today(pack: MergedPack) -> date:
    """The date the file is prepared, in the pack's timezone."""
    return datetime.now(ZoneInfo(pack.timezone)).date()


async def _record_hash(conn: AsyncConnection, job_id: uuid.UUID, fmt: str, document: bytes) -> None:
    """Writes down the SHA-256 of the file as built; the download checks the file it hands over against it. The row
    is append-only, so a second insert for one job fails the job loudly rather than leave a hash that does not
    match the stored file (a job that stopped before committing has no row yet)."""
    await conn.execute(
        "insert into app.transcript_files (job_id, fmt, sha256) values (%s, %s, %s)",
        (job_id, fmt, sha256_hex(document)),
    )


async def export_transcript(ctx: JobContext) -> None:
    """Builds the requester's Word copy. A job nobody asked for (`requested_by` empty) builds nothing."""
    storage, crypto = services.get_storage(), services.get_crypto()
    async with ctx.transaction() as conn:
        made = await _layout(ctx, conn)
        if made is None:
            return
        layout, pack, received, _ = made
        document = await asyncio.to_thread(  # a long bundle takes a while: the event loop must stay free (F6)
            transcript_docx.build,
            layout, date_order=pack.date_order, language=pack.language, received=received, prepared_on=_today(pack),
            case_label=await _case_label(conn, ctx.case_id),
        )  # fmt: skip
        path = transcript_path(ctx.case_id, ctx.job_id)
        await storage.put(path, await crypto.encrypt(conn, ctx.case_id, document, purpose=path))
        await _record_hash(conn, ctx.job_id, "docx", document)


async def _picture(
    storage: CaseFileStorage, crypto: CaseCrypto, key: bytes, case_id: uuid.UUID, path: str
) -> bytes | None:
    """One page picture, opened in memory only; None when it cannot be fetched (the file goes on without it)."""
    try:
        # shrunk at once, so a long bundle never holds every full-size picture at the same time
        return await asyncio.to_thread(
            transcript_pdf.prepare_picture,
            await crypto.open_with(key, case_id, await storage.get(path), purpose=path),
        )
    except Exception as error:  # noqa: BLE001 - one missing picture must not stop the file; only the type is logged
        log.warning("transcript picture unavailable (%s)", type(error).__name__)
        return None


async def _pictures(
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    key: bytes,
    case_id: uuid.UUID,
    pages: Sequence[tuple[int, str | None]],
) -> list[tuple[int, bytes | None]]:
    """Every page's picture in page order, at most PICTURES_AT_ONCE under way. No database connection is used, so
    none is shared; a stop or an error ends the pictures under way before this returns."""
    found: list[tuple[int, bytes | None]] = [(number, None) for number, _ in pages]
    waiting = iter(enumerate(pages))

    async def fetch() -> None:
        for at, (number, path) in waiting:
            if path:
                found[at] = (number, await _picture(storage, crypto, key, case_id, path))

    async with asyncio.TaskGroup() as group:
        for _ in range(PICTURES_AT_ONCE):
            group.create_task(fetch())
    return found


async def _build_pdf(*args: Any, **kwargs: Any) -> bytes:
    """`build_pdf`, one at a time on its own thread. A cancelled build that is waiting never starts; one under way is
    told to stop, so the thread is soon free for the next."""
    stop = threading.Event()
    build = functools.partial(transcript_pdf.build_pdf, *args, stopped=stop.is_set, **kwargs)
    try:
        return await asyncio.get_running_loop().run_in_executor(_PDF_THREAD, build)
    except asyncio.CancelledError:
        stop.set()
        raise


async def export_transcript_pdf(ctx: JobContext) -> None:
    """Builds the requester's PDF: the same layout as the Word copy, then a picture of every page.

    The slow part (pictures, building) holds no connection and stays off the event loop, so the worker's heartbeat
    and its other jobs go on (F6)."""
    storage, crypto = services.get_storage(), services.get_crypto()
    async with ctx.transaction() as conn:
        made = await _layout(ctx, conn)
        if made is None:
            return
        layout, pack, received, _ = made
        pages = await repo.page_pictures(conn, ctx.case_id)
        case_label = await _case_label(conn, ctx.case_id)
        key = await crypto.key(conn, ctx.case_id, create=True)
    pictures = await _pictures(storage, crypto, key, ctx.case_id, pages)
    document = await _build_pdf(
        layout, pictures, date_order=pack.date_order, language=pack.language, received=received,
        prepared_on=_today(pack), case_label=case_label,
    )  # fmt: skip
    path = transcript_path(ctx.case_id, ctx.job_id, "pdf")
    crypto.forget(ctx.case_id)  # ask the database again: nothing is stored once the case's key is destroyed
    async with ctx.transaction() as conn:
        await storage.put(path, await crypto.encrypt(conn, ctx.case_id, document, purpose=path))
        await _record_hash(conn, ctx.job_id, "pdf", document)


def _missing(error: StorageError) -> bool:
    """True when storage said the object is not there (not any other fault)."""
    return str(error).rsplit(" ", 1)[-1] in ("400", "404")


async def take(
    conn: AsyncConnection,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    job_id: uuid.UUID,
    fmt: str = "docx",
) -> bytes:
    """The Word file, once. That it was taken is the audit row, so a copy that could not be removed is never
    handed over twice; the caller removes the stored copy after the transaction commits (`remove`)."""
    path = transcript_path(case_id, job_id, fmt)
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (path,))
    cur = await conn.execute(
        "select 1 from app.audit_log where case_id = %s and action = %s and target = %s",
        (case_id, DOWNLOADED, f"export:{job_id}"),
    )
    if await cur.fetchone() is not None:
        raise ApiError("not_found", "This file has already been downloaded.", 404)
    try:
        blob = await storage.get(path)
    except StorageError as error:
        if _missing(error):
            raise ApiError("not_found", "This file has already been downloaded.", 404) from None
        raise ApiError("unavailable", "File storage is not ready.", 503) from None
    data = await crypto.decrypt(conn, case_id, blob, purpose=path)
    cur = await conn.execute("select sha256 from app.transcript_files where job_id = %s", (job_id,))
    recorded = await cur.fetchone()
    if recorded is None:
        # A file built before the hash was recorded has none (such files are removed within a day). A job made
        # after that has one, written in the transaction that stored the file, so its absence is not a gap to excuse.
        cur = await conn.execute("select created_at from app.jobs where id = %s", (job_id,))
        made = await cur.fetchone()
        if made is None or made[0] >= HASH_RECORDED_FROM:
            raise ApiError("hash_mismatch", "This file does not match the file that was built.", 409)
    elif recorded[0] != sha256_hex(data):
        raise ApiError("hash_mismatch", "This file does not match the file that was built.", 409)
    await audit.record(conn, action=DOWNLOADED, target=f"export:{job_id}", case_id=case_id)
    return data


REMOVE = "reader.transcript_remove"


async def defer_remove(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID, fmt: str = "docx") -> None:
    """Writes down, in the caller's transaction, that the stored copy is to go once the download is recorded. The
    worker removes it (`_remove`), so a restart between the commit and the removal cannot leave it behind."""
    await deferred.defer_call(conn, REMOVE, {"case_id": str(case_id), "job_id": str(job_id), "fmt": fmt})


@deferred.call(REMOVE)
async def _remove(conn: AsyncConnection, args: dict[str, str]) -> None:
    """Removes the stored copy. Safe to run twice: a copy already gone is success; a storage fault is raised so the
    next delivery tries again."""
    path = transcript_path(uuid.UUID(args["case_id"]), uuid.UUID(args["job_id"]), args["fmt"])
    await services.get_storage().delete([path])


def register(reg: JobRegistry) -> None:
    reg.kind(KIND, changes_case=False, runs_on_hold=True)(export_transcript)
    reg.kind(KIND_PDF, changes_case=False, runs_on_hold=True)(export_transcript_pdf)


register(registry)
