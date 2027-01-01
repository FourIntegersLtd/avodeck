"""How long each pipeline stage took, kept as a row in `stage_timings` (migration 0168) from the numbers `steplog`
writes on its `end` line. Ids, counts, milliseconds and two closed labels only (rule 6).

A timing that cannot be written never fails or slows the job: the error's class is logged and the job carries on.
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

STAGES = frozenset({"split", "ocr", "sort", "duplicates", "missing", "embed"})
OUTCOMES = frozenset({"ok", "paused", "cancelled", "failed"})
WRITE_SECONDS = 5.0  # a slow database must not hold the job up

UPSERT = """
insert into app.stage_timings (case_id, job_id, stage, attempt, pages, ms, slowest_page_ms, model_calls,
  input_tokens, output_tokens, outcome, started_at, finished_at)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
on conflict (job_id, stage, attempt) do update set pages = excluded.pages, ms = excluded.ms,
  slowest_page_ms = excluded.slowest_page_ms, model_calls = excluded.model_calls,
  input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens, outcome = excluded.outcome,
  started_at = excluded.started_at, finished_at = excluded.finished_at
"""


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


async def _write(ctx: JobContext, t: Timing) -> None:
    async with ctx.transaction() as conn:
        await conn.execute(
            UPSERT,
            (
                t.case_id, t.job_id, t.stage, max(t.attempt, 0), t.pages, t.ms, t.slowest_page_ms, t.model_calls,
                t.input_tokens, t.output_tokens, t.outcome, t.started_at, t.finished_at,
            ),
        )  # fmt: skip


async def write(ctx: JobContext, timing: Timing | None) -> None:
    """Stores one row. Never raises (a cancelled job is left to end as it was); logs the exception class only."""
    if timing is None or timing.stage not in STAGES or timing.outcome not in OUTCOMES:
        return
    try:
        await asyncio.wait_for(_write(ctx, timing), WRITE_SECONDS)
    except Exception as exc:  # noqa: BLE001 - a timing is never worth a job
        logger.warning(
            "stage timing not written stage=%s job=%s error=%s", timing.stage, timing.job_id, type(exc).__name__
        )
