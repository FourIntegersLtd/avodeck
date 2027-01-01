"""What the split step and the one pass (ingest.py) both do, once: reading a stored document, the timed-out-cut
fallback, the upload budget, sealing, bounded concurrency and bringing a failed page back. Counts and codes only."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

from psycopg import AsyncConnection

from app.core import sandbox
from app.core.contracts.page_states import advance_page
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.features.pipeline import convert, page_versions, parser_calls, parsing, repo, review_obligations, steplog
from app.features.pipeline.batches import BatchRunClosed
from app.features.pipeline.wiring import PipelineServices

CONCURRENCY = 3  # model calls (extraction, references, entries); the AI kit's own limits replace it
MAX_TIMED_OUT_CUTS = 3  # cuts of one document that may time out before it is marked damaged and left alone
PART_OBJECT = "file"  # the one sealed object under a part's prefix
log = logging.getLogger(__name__)

Stop = Callable[[], Awaitable[bool]]


class Altered(Exception):
    """The stored bytes are not the bytes that were uploaded or scanned (PV-07): the whole-file SHA-256, the length
    or the part count differs. Carries no content."""


async def stored_chunks(
    ctx: JobContext, services: PipelineServices, prefix: str, pins: dict[str, str | None] | None = None
) -> AsyncIterator[bytes]:
    """A stored document's chunks, one at a time: read from S3 with no connection held, then opened in a short
    transaction of its own. At most one sealed and one opened chunk are in memory at once. With `pins`, each part
    is read from the object version first read for it."""
    for path in sorted(await services.storage.list(prefix)):
        if pins is None:
            blob = await services.storage.get(path)
        else:
            blob, pins[path] = await services.storage.get_pinned(path, version=pins.get(path))
        async with ctx.transaction() as conn:
            opened = await services.crypto.decrypt(conn, ctx.case_id, blob, purpose=path)
        del blob
        yield opened


async def seal_all(
    ctx: JobContext, services: PipelineServices, files: Sequence[tuple[str, bytes]]
) -> list[tuple[str, bytes]]:
    """Encrypts each file in one short transaction (the key is cached; no storage call is made inside)."""
    async with ctx.transaction() as conn:
        return [(path, await services.crypto.encrypt(conn, ctx.case_id, data, purpose=path)) for path, data in files]


async def cut_window(
    path: str,
    window: list[int],
    *,
    gave_up: Callable[[], bool],
    spent: Callable[[sandbox.SandboxError], Awaitable[None]],
) -> tuple[dict[int, bytes], dict[int, str]]:
    """The window's pages cut in one sandbox call; if that fails, each alone, so only a page that fails by itself is
    lost. Returns (page -> one-page PDF, page -> the code its cut failed with). `spent` is told of each failure and
    `gave_up` says when no more of the document is to be cut. A failure that is not the file's doing raises."""
    if gave_up():
        return {}, dict.fromkeys(window, "timed_out")
    try:
        return dict(zip(window, await sandbox.run(parsing.cut_pages, path, window), strict=True)), {}
    except sandbox.SandboxError as error:
        if not parser_calls.is_input_fault(error):
            raise  # no child could run it: the job is retried, no page is lost
        await spent(error)
    found: dict[int, bytes] = {}
    failed: dict[int, str] = {}
    for index in window:  # one of them is the trouble: cut each alone (this is the second try for a page)
        if gave_up():
            failed[index] = "timed_out"
            continue
        try:
            found[index] = (await sandbox.run(parsing.cut_pages, path, [index]))[0]
        except sandbox.SandboxError as error:
            if not parser_calls.is_input_fault(error):
                raise
            failed[index] = error.code
            await spent(error)
    return found, failed


async def within_upload_budget(
    conn: AsyncConnection, limits: convert.Limits, document_id: uuid.UUID, files: int, size: int
) -> bool:
    """Whether opening this file (`files` members of `size` bytes) keeps everything unpacked from its ORIGINAL upload
    (zips in zips, emails with attachments, at any depth) inside the one set of limits. The original is locked first,
    so sibling splits cannot each spend the same budget."""
    root = await repo.lock_upload_root(conn, document_id)
    used_files, used_size = await repo.unpacked_so_far(conn, root, document_id)
    return used_files + files <= limits.max_members and used_size + size <= limits.max_bytes


async def recut(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """A page that had failed and now has its picture goes back to `cut` ("retry from the start"). Call before the
    page's own update: it takes the revision locks first."""
    cur = await conn.execute("select 1 from app.pages where id = %s and state = 'failed'", (page_id,))
    if await cur.fetchone() is not None:
        await advance_page(conn, page_id, "cut")


async def first_version(conn: AsyncConnection, ctx: JobContext, page: repo.PageRow, picture_hash: bytes) -> None:
    """The new picture's source version. A half of a split page takes on what was still to read on that page, once
    every half has its version."""
    family = await repo.split_family(conn, page.document_id)
    event = f"{'split' if family else 'ingest'}:{ctx.job_id}"
    await page_versions.new_source_version(conn, ctx.case_id, page.id, event, picture_hash, rotation=page.rotation)
    if family:
        await review_obligations.carry_to_split(conn, ctx.case_id, *family)


async def bounded[T](
    items: Sequence[T],
    work: Callable[[T], Awaitable[None]],
    limit: int = CONCURRENCY,
    stop: Stop | None = None,
    *,
    label: Callable[[T], int | None] | None = None,
) -> None:
    """Run `work` on every item, at most `limit` at once.

    After an error (a pause, `ProcessingPaused`, included) no new item starts, items already running finish
    (their model calls are already paid for), then the first error is raised. A cancellation, or a closed batch
    run (`BatchRunClosed`), cancels the running items at once.

    With `stop`, it is asked before each item starts: once it says yes, no new item starts, items
    already running finish, and the job pauses with reason `cancelled`.

    With `label` (the item's page number), the step being logged (`steplog`) is told how long each page
    took and which page failed with what.
    """
    gate = asyncio.Semaphore(limit)
    stopped = False
    failed: Exception | None = None
    run = steplog.current() if label is not None else None

    async def run_one(item: T) -> None:
        if run is None or label is None:
            await work(item)
            return
        started = time.perf_counter()
        try:
            await work(item)
        except Exception as exc:
            page = label(item)
            if not run.has_failed(page):
                outcome = "paused" if isinstance(exc, ProcessingPaused) else "failed"
                run.page_failed(page, exc, outcome, (time.perf_counter() - started) * 1000)
            raise
        run.page_ok(label(item), (time.perf_counter() - started) * 1000)

    async def one(item: T) -> None:
        nonlocal stopped, failed
        async with gate:
            if failed is not None:
                return
            try:
                if stopped or (stop is not None and await stop()):
                    stopped = True
                    return
                if failed is not None:  # another item failed while `stop` was being asked
                    return
                await run_one(item)
            except BatchRunClosed:
                raise
            except Exception as exc:
                failed = failed or exc

    tasks = [asyncio.create_task(one(item)) for item in items]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    if failed is not None:
        raise failed
    if stopped:
        raise ProcessingPaused("cancelled")
