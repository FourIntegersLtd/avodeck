"""One log format for every pipeline step, so a failure can be pinpointed from the log alone.

Every line is `pipeline step=<step> event=<event> job=<id> case=<id> key=value ...`:

- `start`: unit, todo, done (already finished, skipped), concurrency;
- `page_failed` (WARNING): page number, attempt, outcome, exception class, HTTP status, vendor request id;
- `failed_pages` (WARNING): the failed page numbers, at most 50 and then `+N more`;
- `end`: outcome, reason code, ok, failed, skipped, total ms, slowest page ms.

- `batch` (sort step, one line per batch of pages): pages, first, last, calls, input_tokens, output_tokens,
  invalid, asked (the group sizes asked, in order), split, retried.

A page-batch child's stages (`timed_step`) write none of the step lines: its batches log themselves.
Every stage, a child's too, also keeps a `stage_timings` row.

Rule 6: only ids, page numbers, counts, milliseconds, status codes and exception CLASS names are written.
Never `str(exc)`, a page's text, a prompt or an answer: an exception message may carry patient text.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core.ai.bedrock import ServiceBusy
from app.core.ai.kit import AiKit, UsageEvent
from app.core.errors import ProcessingPaused
from app.features.pipeline import stage_timings

if TYPE_CHECKING:
    from psycopg import AsyncConnection

    from app.core.jobs import JobContext

logger = logging.getLogger(__name__)

FAILED_PAGES_SHOWN = 50  # a whole-bundle failure must not write thousands of numbers into one log line
_HTTP_CODE = re.compile(r"http_(\d{3})")  # how the OCR client words a refusal: a status, never text
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")  # a vendor request id; anything else is dropped

ASKED_SHOWN = 20  # a batch split to single pages must not write a long list into one log line
_batch: ContextVar[BatchUsage | None] = ContextVar("pipeline_batch_usage", default=None)

Pending = Callable[["AsyncConnection", uuid.UUID], Awaitable[tuple[str, int, int]]]  # unit, to do, already done
_current: ContextVar[StepRun | None] = ContextVar("pipeline_step_run", default=None)


def current() -> StepRun | None:
    """The step being run by `logged_step` in this task, if any."""
    return _current.get()


def _status(exc: BaseException) -> str:
    for name in ("status", "status_code"):
        value = getattr(exc, name, None)
        if isinstance(value, int) and 100 <= value < 600:
            return str(value)
    response = getattr(exc, "response", None)
    if isinstance(response, dict):  # boto-style
        value = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        if isinstance(value, int) and 100 <= value < 600:
            return str(value)
    elif response is not None:
        value = getattr(response, "status_code", None)
        if isinstance(value, int) and 100 <= value < 600:
            return str(value)
    first = exc.args[0] if exc.args else None
    if isinstance(first, str) and (found := _HTTP_CODE.fullmatch(first)):
        return found.group(1)
    return "-"


def _request_id(exc: BaseException) -> str:
    candidates: list[Any] = [getattr(exc, "request_id", None)]
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        candidates.append((response.get("ResponseMetadata") or {}).get("RequestId"))
    elif response is not None:
        headers = getattr(response, "headers", None)
        if headers is not None:
            candidates.append(headers.get("apim-request-id"))
            candidates.append(headers.get("x-request-id"))
    for value in candidates:
        if isinstance(value, str) and _REQUEST_ID.fullmatch(value):
            return value
    return "-"


class StepRun:
    def __init__(
        self,
        job_id: uuid.UUID,
        case_id: uuid.UUID,
        step: str,
        *,
        unit: str,
        todo: int,
        done: int,
        concurrency: int,
        attempt: int,
        quiet: bool = False,
    ) -> None:
        self.job_id, self.case_id, self.step = job_id, case_id, step
        self.unit, self.todo, self.done, self.concurrency, self.attempt = unit, todo, done, concurrency, attempt
        self.quiet = quiet  # measured for its row only: no step lines
        self.ok = 0
        self.failed: list[int | None] = []
        self.slowest_ms = 0.0
        self.measured = False
        self.batch_pages = 0  # pages of finished sort batches, or pages embedded (neither is timed page by page)
        self.model_calls = self.input_tokens = self.output_tokens = 0
        self.timing: stage_timings.Timing | None = None  # what `end` measured, for the `stage_timings` row
        self.first_page_ms: int | None = None  # set by the one pass (ingest.py)
        self.last_page_ms: int | None = None
        self._started = time.perf_counter()
        self._started_at = datetime.now(UTC)
        self._failed_keys: set[int] = set()

    def _head(self, event: str) -> str:
        return f"pipeline step={self.step} event={event} job={self.job_id} case={self.case_id}"

    def elapsed_ms(self) -> int:
        """Since the stage began."""
        return int((time.perf_counter() - self._started) * 1000)

    def add_usage(self, *, calls: int, input_tokens: int, output_tokens: int) -> None:
        self.model_calls += calls
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    def begin(self) -> None:
        self._started = time.perf_counter()
        self._started_at = datetime.now(UTC)
        logger.info(
            "%s unit=%s todo=%d done=%d concurrency=%d",
            self._head("start"),
            self.unit,
            self.todo,
            self.done,
            self.concurrency,
        )

    def has_failed(self, page: int | None) -> bool:
        return page is not None and page in self._failed_keys

    def page_ok(self, page: int | None, ms: float) -> None:
        self.measured = True
        self.slowest_ms = max(self.slowest_ms, ms)
        if not self.has_failed(page):
            self.ok += 1

    def page_failed(self, page: int | None, exc: BaseException, outcome: str = "failed", ms: float = 0.0) -> None:
        self.measured = True
        self.slowest_ms = max(self.slowest_ms, ms)
        self.failed.append(page)
        if page is not None:
            self._failed_keys.add(page)
        if self.quiet:
            return
        logger.warning(
            "%s page=%s attempt=%d outcome=%s error=%s status=%s request=%s",
            self._head("page_failed"),
            "-" if page is None else page,
            self.attempt,
            outcome,
            type(exc).__name__,
            _status(exc),
            _request_id(exc),
        )

    def end(self, outcome: str = "ok", reason: str | None = None, error: BaseException | None = None) -> None:
        """Measures the stage and, unless it is quiet, logs its end."""
        ok = self.ok if self.measured else (self.todo if outcome == "ok" else 0)
        elapsed_ms = (time.perf_counter() - self._started) * 1000
        self.timing = stage_timings.Timing(
            first_page_ms=self.first_page_ms,
            last_page_ms=self.last_page_ms,
            case_id=self.case_id,
            job_id=self.job_id,
            stage=self.step,
            attempt=self.attempt,
            pages=self.batch_pages or ok + len(self.failed),
            ms=int(elapsed_ms),
            slowest_page_ms=round(self.slowest_ms) if self.measured else None,
            model_calls=self.model_calls,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            outcome=outcome,
            started_at=self._started_at,
            finished_at=datetime.now(UTC),
        )
        if self.quiet:
            return
        pages = sorted({p for p in self.failed if p is not None})
        if pages:
            shown = ",".join(str(p) for p in pages[:FAILED_PAGES_SHOWN])
            more = len(pages) - FAILED_PAGES_SHOWN
            logger.warning("%s pages=%s", self._head("failed_pages"), shown + (f"+{more}more" if more > 0 else ""))
        logger.info(
            "%s outcome=%s reason=%s error=%s ok=%d failed=%d skipped=%d ms=%d slowest_ms=%s",
            self._head("end"),
            outcome,
            reason or "-",
            type(error).__name__ if error is not None else "-",
            ok,
            len(self.failed),
            self.done,
            elapsed_ms,
            f"{self.slowest_ms:.0f}" if self.measured else "-",
        )


@contextlib.asynccontextmanager
async def _recorded(ctx: JobContext, run: StepRun) -> AsyncIterator[StepRun]:
    """Runs one stage as the current one and ends it however it ends, then keeps its `stage_timings` row."""
    token = _current.set(run)
    try:
        try:
            yield run
        except ProcessingPaused as paused:
            run.end("paused", reason=paused.reason)
            raise
        except asyncio.CancelledError:
            run.end("cancelled")
            raise
        except Exception as exc:
            run.end("failed", error=exc)
            raise
        else:
            run.end()
    finally:
        _current.reset(token)
        await stage_timings.write(ctx, run.timing)


@contextlib.asynccontextmanager
async def logged_step(ctx: JobContext, step: str, pending: Pending, concurrency: int) -> AsyncIterator[StepRun]:
    """Logs the step's start, then its end however it ends (done, paused with its reason, failed, cancelled)."""
    async with ctx.transaction() as conn:
        unit, todo, done = await pending(conn, ctx.case_id)
    run = StepRun(
        ctx.job_id, ctx.case_id, step, unit=unit, todo=todo, done=done, concurrency=concurrency, attempt=ctx.attempt
    )
    run.begin()
    async with _recorded(ctx, run):
        yield run


@contextlib.asynccontextmanager
async def timed_step(ctx: JobContext, step: str) -> AsyncIterator[StepRun]:
    """A page-batch child's stage: no step lines (its batches log their own), only its `stage_timings` row."""
    run = StepRun(
        ctx.job_id, ctx.case_id, step, unit="pages", todo=0, done=0, concurrency=0, attempt=ctx.attempt, quiet=True
    )
    async with _recorded(ctx, run):
        yield run


@dataclass
class BatchUsage:
    """What one sort batch cost: its pages, the model calls made for it and their token counts. Numbers only."""

    pages: list[int]
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    invalid: int = 0
    sizes: list[int] = field(default_factory=list)

    def asked(self, size: int) -> None:
        """A group of `size` pages is about to be asked of the model."""
        self.sizes.append(size)

    def record(self, input_tokens: int, output_tokens: int, outcome: str) -> None:
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if outcome != "ok":
            self.invalid += 1

    def log(self, job_id: uuid.UUID, case_id: uuid.UUID, step: str = "sort") -> None:
        whole = len(self.pages)
        if (run := current()) is not None:
            run.batch_pages += whole
        shown = ",".join(str(s) for s in self.sizes[:ASKED_SHOWN])
        more = len(self.sizes) - ASKED_SHOWN
        logger.info(
            "pipeline step=%s event=batch job=%s case=%s pages=%d first=%s last=%s calls=%d input_tokens=%s"
            " output_tokens=%s invalid=%d asked=%s split=%s retried=%s",
            step,
            job_id,
            case_id,
            whole,
            min(self.pages) if self.pages else "-",
            max(self.pages) if self.pages else "-",
            self.calls,
            self.input_tokens if self.calls else "-",
            self.output_tokens if self.calls else "-",
            self.invalid,
            (shown + (f"+{more}more" if more > 0 else "")) or "-",
            "yes" if any(s < whole for s in self.sizes) else "no",
            "yes" if self.sizes.count(whole) > 1 else "no",
        )


@contextlib.contextmanager
def batch_usage(pages: Sequence[int]) -> Iterator[BatchUsage]:
    """Collects the model calls made in this task while the block runs, for one batch of `pages`."""
    usage = BatchUsage(list(pages))
    token = _batch.set(usage)
    try:
        yield usage
    finally:
        _batch.reset(token)


def current_batch() -> BatchUsage | None:
    return _batch.get()


def _count_usage(event: UsageEvent) -> None:
    if (run := current()) is not None:  # counted as it happens, so a batch or stage that fails keeps its cost
        run.add_usage(calls=1, input_tokens=event.input_tokens, output_tokens=event.output_tokens)
    usage = _batch.get()
    if usage is not None:
        usage.record(event.input_tokens, event.output_tokens, "ok" if event.ok else "invalid_output")


def tap_usage(kit: AiKit) -> None:
    """Has each model call the kit records (its `ai_calls` row) also count into the stage and the batch being run in
    this task, through the kit's public `usage_hooks`. Safe to call again: the hook is added once, and kits made by
    `with_retries` share the list."""
    hooks = getattr(kit, "usage_hooks", None)  # a test double without the list simply goes uncounted
    if hooks is not None and _count_usage not in hooks:
        hooks.append(_count_usage)


@dataclass
class CallCost:
    """What the kit's sends cost one batch: time waiting for a request slot or the token quota, and sends that failed as
    `ServiceBusy`: a 429, a temporary outage, a timeout or a dropped connection."""

    wait_s: float = 0.0
    rate_limited: int = 0


_cost: ContextVar[CallCost | None] = ContextVar("pipeline_call_cost", default=None)


@contextlib.contextmanager
def call_cost() -> Iterator[CallCost]:
    """Collects the slot waits and busy refusals of the calls made in this task while the block runs."""
    cost = CallCost()
    token = _cost.set(cost)
    try:
        yield cost
    finally:
        _cost.reset(token)


def waited(seconds: float) -> None:
    """Counts a wait for room in the token quota, which is not the kit's, into `call_cost`."""
    if (cost := _cost.get()) is not None:
        cost.wait_s += seconds


def tap_limiter(kit: AiKit) -> None:
    """Counts the kit's slot waits and busy refusals into `call_cost`. The kit reports neither, so this wraps its
    send and its detached slot wait on this one instance; the calls themselves are unchanged. Safe to call again."""
    inner: Any = kit
    if getattr(inner, "_focus_tapped", False) or not hasattr(inner, "_send"):
        return
    send, slot = inner._send, inner._wait_for_slot_detached

    async def counted(*args: Any, **kwargs: Any) -> Any:
        try:
            return await send(*args, **kwargs)
        except ServiceBusy:
            if (cost := _cost.get()) is not None:
                cost.rate_limited += 1
            raise

    async def timed(*args: Any, **kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            return await slot(*args, **kwargs)
        finally:
            if (cost := _cost.get()) is not None:
                cost.wait_s += time.monotonic() - started

    inner._send, inner._wait_for_slot_detached, inner._focus_tapped = counted, timed, True
