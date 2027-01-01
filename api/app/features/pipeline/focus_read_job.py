"""The `read_focus_entries` job: the AI read of the entries no other search raised (T-07d, decision 0048).

`score_focus` queues it in the transaction that stores its piles, when the version froze `ai_read` and the flag is on;
the sort has already written its run record with every entry still to ask about as not covered, and each batch brings
the record up to date, so a job that dies is a search that failed in part or in full. The piles open once this job has
ended, however it ended. It asks a batch at a time (`focus_read.py`), and stores each
batch in a transaction of its own, so a job that starts again asks only about what is not stored yet. It does not hold
the case, and no transaction is open while the model is asked.

It can only raise. An entry without a usable answer is stored as `not_read` and counted as not covered: the run is then
`partial` or `failed`, never taken for "no link". It is asked about in at most `focus_read_repo.MOST_SORTS` sorts of the
version, because every decision about a page sorts again and each call costs money. The try is counted, and the entry
marked as being asked about, in a transaction that ends before the call: a second job that runs beside this one leaves
those entries alone and asks about the others, and a job that dies has used the tries it may have paid for. Only a
request that cannot have reached the model gives its try back: a busy service, a timeout and a refusal do not. When the
model is not there (or the case's cost limit is reached) it asks no further and the job still finishes: the other
searches' piles are not held back by this one. An error while storing ends the run, and the worker tries the job again.

A sort that runs beside this job leaves the entries this job is asking about to it, and queues no read when nothing
else is left to ask about. When the job then ends, or a run of it fails, without an answer for an entry that has a try
left, it queues one more read. That one queues another only after yet another such sort, so this ends.

Logs hold ids and the kind of error only (rule 6).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

from app.core.ai import pii
from app.core.ai.kit import AiKit, UsageEvent
from app.core.contracts.focus import (
    current_focus_version,
    enabled_routes,
    focus_issues,
    on_for_case,
    queue_focus_reading,
    version_settings,
)
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext, checkout_cap
from app.features.pipeline import (
    extract,
    focus_raises_repo,
    focus_read,
    focus_read_repo,
    focus_repo,
    focus_runs,
    repo,
    review_obligations,
)
from app.features.pipeline.focus_read import BatchRead, Item
from app.features.pipeline.focus_read_repo import Claim
from app.features.pipeline.focus_repo import EntryRow
from app.features.pipeline.focus_text import open_words, words_of
from app.features.pipeline.service import bounded
from app.features.pipeline.wiring import current, registry

log = logging.getLogger(__name__)

AT_ONCE = 3  # batches asked about at the same time
BUSY = "service_busy"  # the one reason to go on: the next batch may get through
BUSY_LIMIT = 3  # batches in a row

_answered_by: ContextVar[str | None] = ContextVar("focus_read_answered_by", default=None)


def _note_model(event: UsageEvent) -> None:
    """The kit calls this in the task that asked, so batches asked at the same time do not mix."""
    if event.task_id == focus_read.TASK_ID:
        _answered_by.set(event.model_id)


class _Stop:
    """Whether to ask any further."""

    def __init__(self, asked: bool) -> None:
        self.now, self.busy = not asked, 0

    def after(self, done: BatchRead) -> None:
        self.busy = self.busy + 1 if done.paused == BUSY else 0
        self.now = self.now or self.busy >= BUSY_LIMIT or done.paused not in (None, BUSY)


async def _wanted(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> bool:
    """Whether the flag is still on and the version still the newest: read before each batch, so switching the search
    off or confirming a new version stops the asking."""
    latest = await current_focus_version(conn, case_id)
    return latest is not None and latest.id == focus_version_id and "ai_read" in await enabled_routes(conn, case_id)


async def read_focus_entries(ctx: JobContext) -> None:
    services, started_at = current(), datetime.now(UTC)
    async with ctx.transaction() as conn:
        version = await current_focus_version(conn, ctx.case_id)
        if version is None or not await on_for_case(conn, ctx.case_id):
            return
        settings = await version_settings(conn, ctx.case_id, version.version)
        if settings is None or "ai_read" not in settings.routes:
            return
        issues = [issue.text for issue in await focus_issues(conn, ctx.case_id, version.version)]
        asked = bool(issues) and await _wanted(conn, ctx.case_id, version.id)
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        waiting = await focus_read_repo.to_ask(conn, ctx.case_id, version.id, ctx.job_id) if asked else set()
        rows = [r for r in await focus_repo.entries_to_score(conn, ctx.case_id) if r.entry_id in waiting]

    kit = services.kit
    if kit is None and rows:
        log.warning("no AI read for case %s: no model in this cell", ctx.case_id)
    task, reasons = focus_read.task_for(pack), [reason.key for reason in pack.focus_raise_reasons()]
    size = extract.pages_per_call(kit.settings.extraction_batch_size, kit.primary_limits.pages_per_call) if kit else 1
    cap = checkout_cap(pool_max=ctx.database.max_size, concurrency=services.worker_concurrency)
    at_once = min(AT_ONCE, cap, kit.primary_limits.concurrency if kit else 1)
    run_id, config = None, None
    if kit is not None and asked and rows:  # something to screen, with a model to ask
        direct = kit.settings.direct_models.get(task.model) if kit.direct else None
        config = focus_runs.RunConfig(
            focus_version_id=version.id,
            model_id=direct or kit.settings.models[task.model],
            prompt_version=task.prompt_version,
            prompt_hash=focus_runs.prompt_hash(task.system, task.schema),
            pack_versions=pack.versions,
            max_output_tokens=task.max_tokens,
            batch_settings={
                "entries_per_call": focus_read.MAX_ENTRIES,
                "pages_per_call": size,
                "batches_at_once": at_once,
            },
            code_version=focus_runs.code_version(),
        )
        async with ctx.transaction() as conn:
            run_id = await focus_runs.open_run(
                conn, ctx.case_id, config, job_id=ctx.job_id, waiting=[row.entry_id for row in rows]
            )
    stop, finished, claims = _Stop(asked and kit is not None), 0, list[uuid.UUID]()
    stale = set[uuid.UUID]()
    todo = focus_read.batches(rows, pages=size)

    def strip(text: str) -> str:
        return pii.strip(text, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth).text

    async def ask(
        model: AiKit, items: Sequence[Item], models: dict[uuid.UUID, str], sent: set[uuid.UUID], billed: set[uuid.UUID]
    ) -> Mapping[str, Any]:
        _answered_by.set(None)
        ids = [item.entry_id for item in items]
        text = focus_read.request_text(issues, items, strip)
        sent.update(ids)
        try:
            answer = await model.run_detached(
                ctx.database,
                ctx.case_id,
                task,
                pack=pack,
                text=text,
                names=who.names,
                dates_of_birth=who.dates_of_birth,
                job_id=ctx.job_id,
            )
        finally:
            if _answered_by.get() is not None:  # also when the kit then asked again and that call failed
                billed.update(ids)
        models |= dict.fromkeys(ids, _answered_by.get() or model.settings.models[task.model])
        return answer

    async def record(conn: AsyncConnection) -> None:
        run = await focus_read_repo.run_of(conn, ctx.case_id, version.id, started_at, asked=asked)
        await focus_raises_repo.store_runs(
            conn, ctx.case_id, version.id, [run], pack_versions=pack.versions, rule_set=settings.rule_set
        )

    async def one(batch: list[EntryRow]) -> None:
        nonlocal finished
        done, models = BatchRead({}), dict[uuid.UUID, str]()
        batch_run = run_id
        claim, sent, billed = Claim(uuid.uuid4(), frozenset()), set[uuid.UUID](), set[uuid.UUID]()
        if kit is not None and not stop.now:
            async with ctx.transaction() as conn:
                stop.now = stop.now or not await _wanted(conn, ctx.case_id, version.id)
                items = [] if stop.now else await _items(conn, ctx.case_id, services, batch)
                with_words = {item.entry_id for item in items}
                for row in [] if stop.now else batch:
                    if row.entry_id not in with_words:
                        await focus_read_repo.store_not_eligible(
                            conn,
                            ctx.case_id,
                            version.id,
                            row,
                            review_obligations.NO_WORDS,
                            prompt_version=task.prompt_version,
                            job_id=ctx.job_id,
                        )
                        if run_id is not None:
                            await focus_runs.record(conn, ctx.case_id, run_id, ctx.job_id, [row.entry_id])
                if with_words:
                    claim = await focus_read_repo.claim(
                        conn,
                        ctx.case_id,
                        version.id,
                        [row for row in batch if row.entry_id in with_words],
                        prompt_version=task.prompt_version,
                        job_id=ctx.job_id,
                    )
                    claims.append(claim.batch_id)
                    items = [item for item in items if item.entry_id in claim.entry_ids]
                    if run_id is not None and config is not None and items:
                        batch_run = await focus_runs.run_for_batch(
                            conn, ctx.case_id, config, run_id, job_id=ctx.job_id, claimed=claim.entry_ids
                        )
                        await focus_runs.dispatched(
                            conn, ctx.case_id, batch_run, ctx.job_id, claim.batch_id, claim.entry_ids
                        )
            if items:
                done = await focus_read.read_batch(lambda some: ask(kit, some, models, sent, billed), items, reasons)
                stop.after(done)
        if done.paused is not None:
            log.warning("a batch of entries has no AI read for case %s: %s", ctx.case_id, done.paused)
        async with ctx.transaction() as conn:
            stale.update(
                await focus_read_repo.store_batch(
                    conn,
                    ctx.case_id,
                    version.id,
                    batch,
                    done.reads,
                    models,
                    batch_id=claim.batch_id,
                    unused=(done.unanswered | (claim.entry_ids - sent)) - billed,
                    prompt_version=task.prompt_version,
                    job_id=ctx.job_id,
                )
            )
            if batch_run is not None and claim.entry_ids:
                if done.reads:
                    await focus_runs.answered(conn, ctx.case_id, batch_run, ctx.job_id, claim.batch_id, len(done.reads))
                await focus_runs.record(conn, ctx.case_id, batch_run, ctx.job_id, claim.entry_ids, claim.batch_id)
            await focus_raises_repo.lock_run(conn, version.id, "ai_read")  # batches stored together count each other
            await record(conn)
        finished += 1
        await ctx.progress(min(99, 100 * finished // len(todo)), step="focus")

    async def follow_up(conn: AsyncConnection, failed: Sequence[uuid.UUID] = ()) -> None:
        """One more read, when a sort queued none because this read held the entries, and one still has no answer
        and a try left. `failed`: the claims of a run that ends with an error. With no such sort they stay as they are,
        and the next run of this job asks again."""
        if not asked or kit is None or not await _wanted(conn, ctx.case_id, version.id):
            return
        if await focus_read_repo.passed_over(conn, ctx.case_id, ctx.job_id):
            await focus_read_repo.release(conn, ctx.case_id, failed)
            await focus_runs.released(conn, ctx.case_id, ctx.job_id, failed)
            if await focus_read_repo.to_ask(conn, ctx.case_id, version.id, uuid.uuid4()):  # as a new job sees it
                await queue_focus_reading(conn, ctx.case_id, registry())

    ctx.limit_checkouts(cap)
    if kit is not None:
        kit.usage_hooks.append(_note_model)
    try:
        await bounded(todo, one, at_once)
        async with ctx.transaction() as conn:
            await focus_runs.end(conn, ctx.case_id, ctx.job_id)
            latest = await current_focus_version(conn, ctx.case_id)
            if latest is not None and latest.id == version.id:  # else the newer version has its own sort and read
                await focus_read_repo.lift(conn, ctx.case_id, version.id)
                await follow_up(conn)  # before the run row is locked, as a sort does it
                if stale and await _wanted(conn, ctx.case_id, version.id):  # asked again about the words as they are
                    await queue_focus_reading(conn, ctx.case_id, registry())
                await record(conn)
    except ProcessingPaused:
        raise  # the same job goes on later
    except Exception:
        try:
            async with ctx.transaction() as conn:
                await follow_up(conn, claims)
        except Exception as exc:
            log.warning("no further AI read queued for case %s: %s", ctx.case_id, type(exc).__name__)
        raise
    finally:
        if kit is not None:
            kit.usage_hooks.remove(_note_model)
    await ctx.progress(100, step="focus")


async def _items(conn: AsyncConnection, case_id: uuid.UUID, services: Any, batch: Sequence[EntryRow]) -> list[Item]:
    """The batch's entries with their words. One with no words has nothing to ask about."""
    items: list[Item] = []
    page, words = None, []
    for row in batch:
        if row.page_id != page:
            page, words = row.page_id, await open_words(conn, case_id, services, row.page_id)
        if inside := words_of(row, words):
            items.append(Item(row.entry_id, row.page_id, inside))
    return items
