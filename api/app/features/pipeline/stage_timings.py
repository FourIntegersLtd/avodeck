"""How long each pipeline stage took, kept in `stage_timings` (migration 0168): one row for every run of a stage,
from the numbers `steplog` measures. Ids, counts, milliseconds and two closed labels only (rule 6).

A timing that cannot be written never fails or holds up the job: the error's class is logged and the job carries on.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.jobs import JobContext

logger = logging.getLogger(__name__)

STAGES = frozenset({"split", "ocr", "sort", "duplicates", "missing", "embed", "lane1", "lane2", "lane3", "sweep"})
OUTCOMES = frozenset({"ok", "paused", "cancelled", "failed"})
WRITE_SECONDS = 1.0  # a slow database must not hold the job up

# Only while the case is there. The share lock makes this wait for a purge that has already marked it `deleted`;
# a purge that marks it afterwards removes the row (9024).
INSERT = """
insert into app.stage_timings (case_id, job_id, stage, attempt, pages, ms, slowest_page_ms, model_calls,
  input_tokens, output_tokens, outcome, started_at, finished_at)
select %s::uuid, %s::uuid, %s, %s::int, %s::int, %s::int, %s::int, %s::int, %s::bigint, %s::bigint, %s,
  %s::timestamptz, %s::timestamptz
from app.cases where id = %s and status <> 'deleted' for share
"""
# The same row with the one pass's two page times (0172): only that pass has them.
INSERT_WITH_PAGE_TIMES = INSERT.replace("finished_at)\n", "finished_at, first_page_ms, last_page_ms)\n").replace(
    "%s::timestamptz\n", "%s::timestamptz, %s::int, %s::int\n"
)
_writing: set[asyncio.Task[None]] = set()  # held so a write the job did not wait for is not dropped


@dataclass(frozen=True)
class Timing:
    case_id: uuid.UUID
    job_id: uuid.UUID
    stage: str
    attempt: int
    pages: int
    ms: int
    slowest_page_ms: int | None
    model_calls: int
    input_tokens: int
    output_tokens: int
    outcome: str
    started_at: datetime
    finished_at: datetime
    first_page_ms: int | None = None  # the one pass: to the first `cut` page and to the last (ADR 0050)
    last_page_ms: int | None = None


async def _write(ctx: JobContext, t: Timing) -> None:
    times = () if t.first_page_ms is None and t.last_page_ms is None else (t.first_page_ms, t.last_page_ms)
    async with ctx.transaction() as conn:
        await conn.execute(
            INSERT_WITH_PAGE_TIMES if times else INSERT,
            (
                t.case_id, t.job_id, t.stage, max(t.attempt, 0), t.pages, t.ms, t.slowest_page_ms, t.model_calls,
                t.input_tokens, t.output_tokens, t.outcome, t.started_at, t.finished_at, *times, t.case_id,
            ),
        )  # fmt: skip


async def _bounded(ctx: JobContext, timing: Timing) -> None:
    try:
        await asyncio.wait_for(_write(ctx, timing), WRITE_SECONDS)
    except Exception as exc:  # noqa: BLE001 - a timing is never worth a job
        logger.warning(
            "stage timing not written stage=%s job=%s error=%s", timing.stage, timing.job_id, type(exc).__name__
        )


async def write(ctx: JobContext, timing: Timing | None) -> None:
    """Stores one row. Never raises on a failed write (the exception class is logged). A cancelled stage does not
    wait for it, and a cancellation that arrives during the write goes straight through."""
    if timing is None or timing.stage not in STAGES or timing.outcome not in OUTCOMES:
        return
    task = asyncio.create_task(_bounded(ctx, timing))
    _writing.add(task)
    task.add_done_callback(_writing.discard)
    if timing.outcome != "cancelled":
        await asyncio.shield(task)
