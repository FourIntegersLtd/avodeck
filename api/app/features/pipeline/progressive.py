"""Page events (ADR 0050, `PIPELINE_PROGRESSIVE_READY`): each page is read, compared and extracted as it arrives.

The bundle job runs the split, the reading of words and extraction side by side, each working from what the database
holds, so a job that dies is finished by whoever runs it next. In page order, a page is compared with the pages
before it and, unless it is a copy, claimed and extracted; it is `checked` or `failed` in the transaction that stores
its rows. The steps that look across the whole bundle follow, and only then is the case `ready`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid

from app.core.contracts import page_states
from app.core.contracts.fact_dates import latest_printed_date
from app.core.contracts.page_states import FailureReason, PageStateName, set_processing_state
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.features.pipeline import extract, ingest, page_states_repo, repo, service, steplog
from app.features.pipeline.wiring import PipelineServices

logger = logging.getLogger(__name__)

POLL_S = 0.2
RENEW_S = 300.0  # a claim is renewed well inside `repo.CLAIM_LEASE`
DONE = ("checked", "failed")


async def _pages(ctx: JobContext) -> list[repo.StreamPage]:
    async with ctx.transaction() as conn:
        return await repo.stream_pages(conn, ctx.case_id)


def _page_pending(page: repo.StreamPage) -> bool:
    if page.quarantined:
        return False
    if not page.has_words:  # waiting for its picture or words, unless the picture could not be drawn
        return page.state != "failed" or page.drawn
    return page.state not in DONE or (page.has_words and not page.copy and not page.extracted)


async def reopen(ctx: JobContext) -> None:
    """The case leaves `ready`, and every page waiting to be extracted again goes back to `words_available`."""
    async with ctx.transaction() as conn:
        await page_states.lock_bundle_revisions(conn)
        await repo.begin_own_run(conn, ctx.case_id)
        await repo.reset_undone(conn, ctx.case_id)  # before looking: a page brought back is waiting too
        state, _ = await repo.case_progress(conn, ctx.case_id)
        waiting = [
            p.id
            for p in await repo.stream_pages(conn, ctx.case_id)
            if p.has_words and not p.extracted and not p.copy and not p.quarantined and p.failure != "ocr_failed"
        ]
        if waiting:
            await repo.reopen_bundle_siblings(conn)
        if state == "ready" or (state is not None and waiting):
            await set_processing_state(conn, ctx.case_id, "extracting")
        await page_states_repo.walk(conn, {page_id: ("words_available", None) for page_id in waiting})


async def _follow_states(ctx: JobContext) -> None:
    """Moves on the pages no extraction will move: a copy follows the page it copies, and a page already extracted
    (read before the flag was on, or its words read again) takes the state its rows give it."""
    async with ctx.transaction() as conn:
        targets: dict[uuid.UUID, tuple[PageStateName, FailureReason | None]] = {}
        for p in await repo.stream_pages(conn, ctx.case_id):
            if p.quarantined or not p.has_words:
                continue
            if p.copy:  # it follows its original, also when that one changes after the copy was done
                if p.failure == "ocr_failed" or (p.original_state is None and p.state in DONE):
                    continue
                if p.original_state in (None, "checked") and p.state != "checked":
                    targets[p.id] = ("checked", None)
                elif p.original_state == "failed" and p.state != "failed":
                    targets[p.id] = ("failed", "extraction_failed")
            elif p.extracted and p.state not in DONE:
                targets[p.id] = ("failed", p.failure) if p.failure else ("checked", None)  # type: ignore[assignment]
        await page_states_repo.walk(conn, targets)


async def close(ctx: JobContext) -> None:
    """`ready`, once every page is checked or failed and nothing is left for the whole-bundle steps. Call only after
    they have run: a failure there leaves the case short of `ready`."""
    await _follow_states(ctx)
    async with ctx.transaction() as conn:
        pending = any(_page_pending(p) for p in await repo.stream_pages(conn, ctx.case_id))
        if not pending:  # whatever this case still lacks, the pages the others share are done
            await repo.close_bundle_siblings(conn)
        state, has_pages = await repo.case_progress(conn, ctx.case_id)
        if state is None or not has_pages:  # a case begun without the flag, or none of whose files opened
            return
        if state == "attention_needed" and not await repo.has_cut_page(conn, ctx.case_id):
            return  # no page of any file could be drawn: the expert is told so, not that it is ready
        # the latest date printed anywhere in the bundle, known only now
        await repo.set_date_anchor(conn, ctx.case_id, await latest_printed_date(conn, ctx.case_id))
        if await repo.one_pass_pending(conn, ctx.case_id) or await repo.unscanned_records(conn, ctx.case_id):
            return
        if await repo.pages_to_match(conn, ctx.case_id):
            return
        if pending:
            return
        await set_processing_state(conn, ctx.case_id, "ready")
        first_cut_ms, last_checked_ms = await repo.page_event_times(conn, ctx.case_id)
    logger.info("page events ready first_cut_ms=%d last_checked_ms=%d", first_cut_ms, last_checked_ms)


async def _read(
    ctx: JobContext, services: PipelineServices, splitting: asyncio.Task[None], halted: asyncio.Event
) -> None:
    """The words of every page as soon as it is cut. Once `halted`, only the pages being read are finished."""
    pending = service._pending(services, "ocr")
    async with steplog.logged_step(ctx, "ocr", pending, service.ocr_concurrency(services)):
        tried: list[uuid.UUID] = []
        while not halted.is_set():
            cut = splitting.done()
            async with ctx.transaction() as conn:
                waiting = await repo.pages_without_words(conn, ctx.case_id)
            if waiting and waiting != tried:  # a pass that read nothing is not repeated straight away, or for ever
                tried = waiting
                await service._read_words(ctx, services, halted=halted)
            elif cut:
                return
            else:
                await asyncio.sleep(POLL_S)


def _batch_size(services: PipelineServices) -> int:
    if services.kit is None:
        return 1
    settings = services.kit.settings
    return extract.pages_per_call(settings.extraction_batch_size, services.kit.primary_limits.pages_per_call)


async def _decide_copies(ctx: JobContext, services: PipelineServices, pages: list[repo.StreamPage]) -> None:
    these = {p.id for p in pages}
    async with ctx.transaction() as conn:
        failed = await repo.unhashable_pages(conn, ctx.job_id)
        unhashed = [p for p in await repo.pages_to_hash(conn, ctx.case_id) if p in these and p not in failed]
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
    await service._hash_pages(ctx, services, unhashed)
    await service._compare_copies(ctx, services, pack, these)


async def _renew(ctx: JobContext, page_ids: list[uuid.UUID]) -> None:
    """Keeps this job's claim on the pages of a round that outlasts the lease."""
    while True:
        await asyncio.sleep(RENEW_S)
        try:
            async with ctx.transaction() as conn:
                await page_states.lock_bundle_revisions(conn)  # before any row lock
                await repo.renew_pages(conn, page_ids, ctx.job_id)
        except Exception as exc:  # noqa: BLE001 - tried again next time; class name only
            logger.warning("page claim not renewed error=%s", type(exc).__name__)


async def _extract_claimed(ctx: JobContext, services: PipelineServices, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """Extracts the pages of `ids` this job can claim. Returns those it claimed."""
    async with ctx.transaction() as conn:
        claimed = await repo.claim_pages(conn, ids, ctx.job_id)
        if claimed:
            state, _ = await repo.case_progress(conn, ctx.case_id)
            if state is not None:
                await ingest._advance(conn, ctx.case_id, "extracting")
    if not claimed:
        return []
    renewing = asyncio.create_task(_renew(ctx, claimed))
    try:
        await _reopen_claimed(ctx, claimed)
        await service._extract(ctx, services, only=set(claimed))
    finally:
        renewing.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renewing
        async with ctx.transaction() as conn:
            await repo.release_pages(conn, claimed, ctx.job_id)
    return claimed


async def _reopen_claimed(ctx: JobContext, page_ids: list[uuid.UUID]) -> None:
    """A page extracted again (a copy brought back, a quarantine undone) is `words_available` until it is."""
    async with ctx.transaction() as conn:
        current = {p.id: p for p in await repo.stream_pages(conn, ctx.case_id)}
        await page_states_repo.walk(
            conn,
            {i: ("words_available", None) for i in page_ids if current[i].failure != "ocr_failed"},
        )


async def _heed_stop(ctx: JobContext) -> None:
    if await service._stop(ctx)():
        raise ProcessingPaused("cancelled")


async def sort(ctx: JobContext, services: PipelineServices) -> None:
    """Extraction outside the bundle job (retry, reprocess): the same claim, so no page is paid for twice."""
    waiting = [p.id for p in await _pages(ctx) if p.has_words and not p.extracted and not p.copy and not p.quarantined]
    claimed = await _extract_claimed(ctx, services, waiting)
    if claimed:
        await service._suggest_quarantine(ctx, services)
    else:
        await service._link_pages(ctx, services)
    if len(claimed) < len(waiting):  # another job holds the rest: wait in the queue, and look again
        await _heed_stop(ctx)
        raise ProcessingPaused("busy_processing")


async def _extract_as_ready(
    ctx: JobContext, services: PipelineServices, splitting: asyncio.Task[None], reading: asyncio.Task[None]
) -> bool:
    """Compares and extracts pages in page order as their words arrive. A page waits only for pages before it, and
    extraction waits for a whole call's worth, so the calls are the same whatever order the words came in."""
    size = _batch_size(services)
    tried: set[uuid.UUID] = set()  # extracted once by this run: never asked again here
    compared: set[uuid.UUID] = set()
    while True:
        for task in (splitting, reading):  # a failed or paused split or read opens no gate: no more extraction
            if task.done() and task.exception() is not None:
                task.result()
        cut, read = splitting.done(), reading.done()  # looked at first: what they wrote is then all seen below
        pages = await _pages(ctx)
        arrived: list[repo.StreamPage] = []
        for expected, page in enumerate(pages, start=1):
            waiting = not page.has_words and not page.quarantined and (page.state != "failed" or page.drawn or not cut)
            if not read and (waiting or (not cut and page.page_no != expected)):
                break
            arrived.append(page)
        fresh = [p for p in arrived if p.to_compare and p.id not in compared]
        if fresh:
            await _decide_copies(ctx, services, fresh)
            compared.update(p.id for p in fresh)
            continue
        ready = [
            p.id
            for p in arrived
            if p.has_words and not p.extracted and not p.copy and not p.quarantined and p.id not in tried
        ]
        if not (cut and read):
            ready = ready[: len(ready) // size * size]
        ready = ready[: size * service._extract_concurrency(ctx, services)]  # a round is short: so is a claim
        if ready:
            await service._name_language(ctx, services)
            claimed = await _extract_claimed(ctx, services, ready)
            tried.update(claimed)
            await _follow_states(ctx)
            done = sum(1 for p in await _pages(ctx) if p.state in DONE)
            await ctx.progress(
                min(55, 30 + 25 * done // max(len(pages), 1)),
                step="sort",
                step_done=done,
                step_total=len(pages),
                monotone=True,
            )
            if claimed:
                continue
            await _heed_stop(ctx)  # another job holds these pages
        if cut and read and not ready:
            return bool(tried)
        await asyncio.sleep(POLL_S)


async def process(ctx: JobContext, services: PipelineServices) -> None:
    """The bundle job with progressive readiness."""
    ingest.ONE_PASS.set(False)
    async with ctx.transaction() as conn:
        await page_states.lock_bundle_revisions(conn)
        await repo.begin_own_run(conn, ctx.case_id)
        await repo.reset_undone(conn, ctx.case_id)  # before looking: a page brought back is waiting too
        state, _ = await repo.case_progress(conn, ctx.case_id)
        more = bool(await repo.unscanned_records(conn, ctx.case_id) or await repo.clean_unsplit(conn, ctx.case_id))
        pages = await repo.stream_pages(conn, ctx.case_id)
        # a page being read again is waiting for its words whatever its state still says
        if more or any(_page_pending(p) or not (p.has_words or p.quarantined) for p in pages):
            await repo.reopen_bundle_siblings(conn)
            if state == "ready":
                await set_processing_state(conn, ctx.case_id, "extracting")
    await ctx.progress(service.STEP_STARTS["split"], step="split")
    splitting = asyncio.create_task(service.run_step(ctx, services, "split"))
    halted = asyncio.Event()
    reading = asyncio.create_task(_read(ctx, services, splitting, halted))
    try:
        async with steplog.logged_step(
            ctx, "sort", service._pending(services, "sort"), service._extract_concurrency(ctx, services)
        ):
            extracted = await _extract_as_ready(ctx, services, splitting, reading)
    except asyncio.CancelledError:
        splitting.cancel()
        reading.cancel()
        raise
    except Exception:
        halted.set()  # the pages in flight are finished; no more are sent to be read
        raise
    finally:
        # what is being read is finished and kept whatever happened to extraction: it is paid for
        ended = await asyncio.gather(splitting, reading, return_exceptions=True)
    for error in ended:
        if isinstance(error, BaseException):
            raise error
    async with ctx.transaction() as conn:
        read = any(p.has_words for p in await repo.stream_pages(conn, ctx.case_id))
        if read and (await repo.case_progress(conn, ctx.case_id))[0] is not None:
            await ingest._advance(conn, ctx.case_id, "checking")
    await service._link_pages(ctx, services)  # a run that stopped before linking left nothing to extract
    if extracted:
        await service._suggest_quarantine(ctx, services)
    await service._run_steps(ctx, services, service.STEPS[3:])  # copies left over, gaps, missing documents
    await close(ctx)
    await service._finish(ctx, services)
