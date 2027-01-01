"""Stage timings: a timing that cannot be written never fails or slows the job, and says only a class name (rule 6)."""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.features.pipeline import steplog

pytestmark = pytest.mark.anyio
JOB, CASE = uuid.uuid4(), uuid.uuid4()
SECRET = "Jane Testpatient zz943 zz476 zz5919"


class BrokenCtx:
    job_id, case_id, attempt = JOB, CASE, 1
    opened = 0

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        self.opened += 1
        if self.opened > 1:  # the first is the step counting its work; the timing's own write is the second
            raise RuntimeError(SECRET)
        yield None


async def test_a_timing_that_cannot_be_written_does_not_fail_the_job(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ZeroDivisionError):  # the job's own error comes through, not the timing's
        async with steplog.logged_step(BrokenCtx(), "ocr", _pending, 4) as run:  # type: ignore[arg-type]
            run.page_ok(1, 10.0)
            raise ZeroDivisionError
    text = "\n".join(r.getMessage() + str(r.args) for r in caplog.records)
    assert "RuntimeError" in text
    assert SECRET not in text and "Testpatient" not in text


async def test_a_finished_stage_keeps_its_counts_for_the_row() -> None:
    run = steplog.StepRun(JOB, CASE, "sort", unit="pages", todo=3, done=0, concurrency=2, attempt=2)
    run.begin()
    run.page_ok(1, 40.0)
    run.page_ok(2, 90.0)
    run.page_failed(3, ValueError("x"), ms=5.0)
    run.add_usage(calls=2, input_tokens=100, output_tokens=30)
    run.end()
    t = run.timing
    assert t is not None
    assert (t.stage, t.attempt, t.pages, t.slowest_page_ms) == ("sort", 2, 3, 90)
    assert (t.model_calls, t.input_tokens, t.output_tokens, t.outcome) == (2, 100, 30, "ok")
    assert t.finished_at >= t.started_at and t.ms >= 0


async def _pending(conn: Any, case: uuid.UUID) -> tuple[str, int, int]:
    return "pages", 1, 0
