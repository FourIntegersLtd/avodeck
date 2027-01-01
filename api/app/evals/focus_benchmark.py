"""`make -C api bench-focus`: the paid, bounded benchmark of the screening request (P8). It asks the real request of
the made-up records in the planted bundles and reports the numbers the production limiter and the output cap need.

Each request is built as the job builds it (`focus_read.task_for` and `request_text`, identifiers taken out by
`pii.py`), held by the token-aware limiter, sent through the live Bedrock client in the model's own request shape,
and put through the screening's answer checks. The model IDs and region come from the cell config. It has no
database, and takes no case: only the planted bundles are read.

Spend bounds, all applied before a request is sent: nothing without `--confirm-paid`; `--max-calls`; `--max-usd`,
worked out from the prices given, counting every request in flight at its worst (one token a character of input and
the whole output cap). A bound reached ends the run and keeps what was measured.

The report holds counts, token numbers, timings and error class names, never page text, prompts, answers,
fingerprints or word ids (rule 6). It is rewritten after every result.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import math
import os
import statistics
import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import jsonschema_rs
from botocore.exceptions import BotoCoreError, ClientError, ReadTimeoutError

from app.core.ai import bedrock_live, pii
from app.core.ai.bedrock import ModelCallFailure, ModelRequest, ModelUnavailable
from app.core.ai.cell import ModelNotAllowed, check_model
from app.core.ai.kit import looks_cut_off
from app.core.ai.limiter import Reservation, TokenLimiter
from app.core.ai.request_shape import model_family, request_shape
from app.core.config import AiSettings, ConfigError, FocusBatchSettings, ai_settings, focus_batch_settings
from app.core.packs import MergedPack
from app.evals.focus_routes import bundle_files, load
from app.features.pipeline import focus_read
from app.features.pipeline.focus import Word
from app.features.pipeline.focus_read_job import high_estimate

TASK_NAME = "focus-benchmark"
ROLES = ("sonnet", "haiku")  # the order the arms are run in
ARMS = (1, 3, 5, 10)  # entries in a request
PROBE_CAP = 16_384
BURST = 8  # requests sent at once to see how a busy service answers; never raised until it refuses
REPEATS = 5  # requests an arm: enough for a median and a worst case
REMOVED_VARIABLES = ("DATABASE_URL", "SUPABASE_", "RESEND_", "SENTRY_")
CANNOT_RUN = 2
PROVIDER = "bedrock"  # the only service measured
NO_ID = "no model id in the cell config"
NO_SHAPE = "no known request shape for its family"
NOT_OFFERED = "the service does not offer it to this account"
NOT_ALLOWED = "the cell may not call it: is PIPELINE_LANES on?"
_STOP_REASONS = frozenset(
    {
        "end_turn",
        "tool_use",
        "max_tokens",
        "stop_sequence",
        "guardrail_intervened",
        "content_filtered",
        "model_context_window_exceeded",
    }
)
_THINKING_FIELDS = ("reasoningTokens", "thinkingTokens")  # Converse names none today; kept if it starts to

clock: Callable[[], float] = time.monotonic
sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


def live_client(settings: AiSettings, env: Mapping[str, str]) -> bedrock_live.LiveBedrock:
    """The cell's Bedrock client, with the keys of the cell config only (never the SDK's own credential chain)."""
    key, secret = env.get("AWS_ACCESS_KEY_ID", "").strip(), env.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if not key or not secret:
        raise ConfigError("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are not set")
    token = env.get("AWS_SESSION_TOKEN", "").strip() or None
    return bedrock_live.LiveBedrock(settings, bedrock_live.AwsCredentials(key, secret, token))


# What is asked -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Material:
    pack: MergedPack
    issues: tuple[str, ...]
    items: tuple[focus_read.Item, ...]


def material(issues: int) -> Material:
    """The issues of the first `issues` planted bundles, and their entries taken turn about, each on a page of its
    own. The same every time."""
    bundles = [load(path) for path in bundle_files()[:issues]]
    if not bundles:
        raise ConfigError("there are no planted bundles to ask about")
    longest = max(len(bundle.rows) for bundle in bundles)
    rows = [bundle.rows[n] for n in range(longest) for bundle in bundles if n < len(bundle.rows)]
    items = tuple(
        focus_read.Item(
            entry_id=str(row["id"]),  # type: ignore[arg-type]
            page_id=str(row["id"]),  # type: ignore[arg-type]
            words=tuple(Word(f"p{page}w{n}", word) for n, word in enumerate(str(row["text"]).split(), start=1)),
        )
        for page, row in enumerate(rows, start=1)
    )
    return Material(bundles[0].pack, tuple(bundle.issue_text for bundle in bundles), items)


@dataclass(frozen=True)
class Asked:
    """One request, ready to send."""

    request: ModelRequest
    items: tuple[focus_read.Item, ...]
    issues: int
    accepts: Mapping[str, Any]
    estimated_input: int  # as the job estimates it: characters of the instructions and request, over four
    most_input: int  # an upper bound for the spend: a token a character, schema and pack context included
    quota_input: int  # what the job admits the limiter on


def build(about: Material, model_id: str, entries: int, repeat: int, max_tokens: int) -> Asked:
    pack = about.pack
    start = entries * repeat
    items = tuple(about.items[(start + n) % len(about.items)] for n in range(entries))

    def strip(text: str) -> str:
        return pii.strip(text, pack=pack).text

    task = focus_read.task_for(pack, entries=entries, issues=len(about.issues), max_tokens=max_tokens)
    text = strip(focus_read.request_text(about.issues, items, strip))  # the kit strips the whole text again
    context = pack.prompt_context(task.task_id)
    request = ModelRequest(
        model_id=model_id,
        system=task.system,
        context=context,
        text=text,
        schema=task.schema,
        max_tokens=task.max_tokens,
        task_id=task.task_id,
    )
    most = len(task.system) + len(text) + len(json.dumps(dict(context))) + len(json.dumps(dict(task.schema))) + 2000
    quota = high_estimate(task.system + text + json.dumps(task.schema) + json.dumps(context, default=str))
    estimate = (len(task.system) + len(text)) // 4
    return Asked(request, items, len(about.issues), task.accepts or task.schema, estimate, most, quota)


# Money ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Price:
    input_per_million: float
    output_per_million: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / 1_000_000


class BoundReached(Exception):
    """`max_calls` or `max_usd`: nothing more is sent."""


class Budget:
    def __init__(self, max_calls: int, max_usd: float) -> None:
        self.max_calls, self.max_usd = max_calls, max_usd
        self.calls = 0
        self.spent = 0.0
        self.in_flight = 0.0

    def take(self, worst: float) -> None:
        """Count a request about to be sent, or raise."""
        if self.calls >= self.max_calls:
            raise BoundReached("max_calls")
        if self.spent + self.in_flight + worst > self.max_usd:
            raise BoundReached("max_usd")
        self.calls += 1
        self.in_flight += worst

    def settle(self, worst: float, cost: float) -> None:
        self.in_flight -= worst
        self.spent += cost


# What is seen ---------------------------------------------------------------------------------------------

_SEEN: ContextVar[dict[str, Any] | None] = ContextVar("focus_benchmark_seen", default=None)


def _vetted(code: object) -> str:
    return str(code) if str(code) in bedrock_live._KNOWN_CODES else "unknown"


def _refusal(exc: ClientError) -> dict[str, Any]:
    return {
        "error_code": _vetted(exc.response.get("Error", {}).get("Code")),
        "status": exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode"),
    }


class _Watched:
    """The boto client, noting what `ModelResponse` does not carry: the stop reason, any thinking tokens, and the
    service's own code for a failure."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def converse(self, **params: Any) -> Any:
        seen = _SEEN.get()
        try:
            reply = self.inner.converse(**params)
        except ClientError as exc:
            if seen is not None:
                seen.update(_refusal(exc))
            raise
        except BotoCoreError as exc:
            if seen is not None:
                seen["transport_error"] = type(exc).__name__
            raise
        if seen is not None:
            reason = reply.get("stopReason")
            usage = reply.get("usage") or {}
            seen["stop_reason"] = reason if reason in _STOP_REASONS else "other"
            seen["thinking_tokens"] = next((int(usage[f]) for f in _THINKING_FIELDS if f in usage), None)
        return reply

    def count_tokens(self, **params: Any) -> Any:
        return self.inner.count_tokens(**params)


@dataclass
class Row:
    """One request. `outcome`: accepted, refused_by_check, cut_short, 429, busy,
    timed_out, dropped, error or never_admitted."""

    kind: str  # arm, probe_token_count, probe_output_cap or burst
    role: str
    entries: int
    issues: int
    max_tokens: int
    outcome: str = "error"
    estimated_input_tokens: int = 0
    limiter_estimate_tokens: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    stop_reason: str | None = None
    entries_accepted: int | None = None
    latency_s: float = 0.0
    limiter_wait_s: float = 0.0
    error_class: str | None = None
    error_code: str | None = None
    status: int | None = None
    cost_usd: float = 0.0
    worst_usd: float = 0.0


def _checked(row: Row, asked: Asked, output: Mapping[str, Any], reasons: Sequence[str]) -> None:
    validator = jsonschema_rs.validator_for(dict(asked.accepts))
    valid = validator.is_valid(output)
    reads = focus_read.checked(asked.items, output, reasons, asked.issues) if valid else {}
    row.entries_accepted = len(reads)
    if len(reads) == len(asked.items):
        row.outcome = "accepted"
    elif row.stop_reason == "max_tokens" or looks_cut_off(row.output_tokens or 0, row.max_tokens, output, validator):
        row.outcome = "cut_short"
    else:
        row.outcome = "refused_by_check"


# The report ----------------------------------------------------------------------------------------------


def _incomplete(rows: Sequence[Row], models: Mapping[str, Mapping[str, Any]]) -> str | None:
    """Why a run that reached its end still lacks the numbers it was for; None if it has them. A model reported as
    not run is explained already, unless that leaves nothing measured at all; one lost after it had answered is not."""
    answered: dict[str, set[int]] = collections.defaultdict(set)
    for row in rows:
        if row.kind == "arm" and row.input_tokens is not None:
            answered[row.role].add(row.entries)
    lacking = []
    for role, found in models.items():
        if "stopped" in found:
            lacking.append(f"{role}: {found['stopped']}")
        elif not found["run"]:
            if not answered:
                lacking.append(f"{role}: {found['why']}")
        elif role not in answered:
            lacking.append(f"{role}: no arm request was answered")
        elif missing := [n for n in ARMS if n not in answered[role]]:
            lacking.append(
                f"{role}: no answer at {', '.join(map(str, missing))} {'entry' if missing == [1] else 'entries'}"
            )
    return "; ".join(lacking) or None


def _spread(values: Sequence[float]) -> dict[str, float] | None:
    return {"median": round(statistics.median(values), 3), "worst": round(max(values), 3)} if values else None


def _count(rows: Sequence[Row]) -> dict[str, int]:
    outcomes = collections.Counter(row.outcome for row in rows)
    return {
        "requests": len(rows),
        "accepted": outcomes["accepted"],
        "refused_by_check": outcomes["refused_by_check"],
        "cut_short": outcomes["cut_short"],
        "rate_limited": outcomes["429"],
        "busy": outcomes["busy"],
        "timed_out": outcomes["timed_out"],
        "dropped": outcomes["dropped"],
        "errors": outcomes["error"] + outcomes["never_admitted"],
    }


def _summary(rows: Sequence[Row]) -> list[dict[str, Any]]:
    found = []
    for role in ROLES:
        for entries in ARMS:
            arm = [r for r in rows if r.kind == "arm" and r.role == role and r.entries == entries]
            if not arm:
                continue
            answered = [r for r in arm if r.input_tokens is not None]
            # a request that timed out took at least this long, so leaving it out would flatter the worst
            timed = [r.latency_s for r in arm if r.input_tokens is not None or r.outcome == "timed_out"]
            thinking = [r.thinking_tokens for r in answered if r.thinking_tokens is not None]
            found.append(
                {
                    "role": role,
                    "entries": entries,
                    **_count(arm),
                    "latency_s": _spread(timed),
                    "limiter_wait_s": _spread([r.limiter_wait_s for r in arm]),
                    "input_tokens": _spread([r.input_tokens or 0 for r in answered]),
                    "output_tokens": _spread([r.output_tokens or 0 for r in answered]),
                    "output_tokens_per_entry": _spread([(r.output_tokens or 0) / r.entries for r in answered]),
                    "thinking_tokens": _spread(thinking),
                    "billed_over_estimated_input": _spread(
                        [(r.input_tokens or 0) / r.estimated_input_tokens for r in answered if r.estimated_input_tokens]
                    ),
                }
            )
    return found


def _shown(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, Mapping):
        return f"{value['median']:g} / {value['worst']:g}"
    return f"{value:g}" if isinstance(value, float) else str(value)


def _table(records: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> list[str]:
    lines = [f"| {' | '.join(columns)} |", "|" + " --- |" * len(columns)]
    return lines + [f"| {' | '.join(_shown(record.get(c)) for c in columns)} |" for record in records]


def _said(model: Mapping[str, Any]) -> str:
    if not model["run"]:
        return str(model["why"])
    stopped = f", then stopped: {model['stopped']}" if "stopped" in model else ""
    return f"run, family {model['family']}{stopped}"


def _markdown(report: Mapping[str, Any]) -> str:
    ended = "partial" if report["partial"] else "complete"
    if report["incomplete"]:
        ended += f" (incomplete: {report['incomplete']})"
    lines = [
        f"Screening benchmark: {ended}; stopped by {report['stopped'] or '-'}; failed {report['failed'] or '-'}.",
        f"Provider {report['provider']}, region {report['region']}.",
        f"Calls sent {report['calls_sent']} of at most {report['bounds']['max_calls']};"
        f" spent ${report['spent_usd']:.4f} of at most ${report['bounds']['max_usd']:g}. Prices from:"
        f" {report['prices']['source']}.",
        "",
        "Models: " + "; ".join(f"{role}: {_said(m)}" for role, m in report["models"].items()),
        "",
        "Arms (times and tokens are median / worst):",
        "",
    ]
    if report["summary"]:
        lines += _table(report["summary"], list(report["summary"][0]))
    probes = [r for r in report["requests"] if r["kind"].startswith("probe")]
    lines += ["", "Probes:", ""]
    lines += _table(probes, ["kind", "role", "max_tokens", "outcome", "input_tokens", "error_class", "error_code"])
    lines += ["", f"Bursts of {BURST} requests at once:", ""]
    bursts = [
        {"role": role, **_count(found)}
        for role in ROLES
        if (found := [Row(**r) for r in report["requests"] if r["kind"] == "burst" and r["role"] == role])
    ]
    lines += _table(bursts, ["role", "requests", "accepted", "rate_limited", "busy", "timed_out", "dropped", "errors"])
    return "\n".join(lines) + "\n"


def _replace(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(text)
    part.replace(path)


# The run -------------------------------------------------------------------------------------------------


class Benchmark:
    def __init__(
        self,
        *,
        settings: AiSettings,
        client: bedrock_live.LiveBedrock,
        about: Material,
        models: Mapping[str, str | None],
        prices: Mapping[str, Price],
        price_source: str,
        budget: Budget,
        repeats: int,
        out: Path,
        sizes: FocusBatchSettings,
    ) -> None:
        self.settings, self.client, self.about = settings, client, about
        self.models, self.prices, self.price_source = models, prices, price_source
        self.budget, self.repeats, self.out = budget, repeats, out
        self.sizes = sizes
        self.answered = {
            role: {"run": True, "family": model_family(model, settings.model_families) or "unknown"}
            if model
            else {"run": False, "why": NO_ID}
            for role, model in models.items()
        }
        self.client.client = _Watched(client.client)
        self.reasons = [reason.key for reason in about.pack.focus_raise_reasons()]
        self.rows: list[Row] = []
        self.stopped: str | None = None
        self.failed: str | None = None
        self.done = False
        self.incomplete: str | None = None

    def write(self) -> None:
        report = {
            "partial": not self.done or self.incomplete is not None,
            "incomplete": self.incomplete,
            "stopped": self.stopped,
            "failed": self.failed,
            "provider": PROVIDER,
            "region": self.settings.bedrock_region,
            "prompt_version": focus_read.PROMPT_VERSION,
            "bounds": {"max_calls": self.budget.max_calls, "max_usd": self.budget.max_usd},
            "prices": {"source": self.price_source, **{role: asdict(p) for role, p in self.prices.items()}},
            "calls_sent": self.budget.calls,
            "spent_usd": self.budget.spent,
            "models": self.answered,
            "summary": _summary(self.rows),
            "requests": [asdict(row) for row in self.rows],
        }
        _replace(self.out, json.dumps(report, indent=1))
        _replace(self.out.with_suffix(".md"), _markdown(report))

    def keep(self, row: Row) -> Row:
        self.rows.append(row)
        self.write()
        return row

    def row(self, kind: str, role: str, asked: Asked) -> Row:
        price, request = self.prices[role], asked.request
        return Row(
            kind=kind,
            role=role,
            entries=len(asked.items),
            issues=asked.issues,
            max_tokens=request.max_tokens,
            estimated_input_tokens=asked.estimated_input,
            limiter_estimate_tokens=asked.quota_input,
            worst_usd=price.cost(asked.most_input, request.max_tokens),
        )

    async def send(
        self, row: Row, asked: Asked, limiter: TokenLimiter | None = None, reservation: Reservation | None = None
    ) -> Row:
        """Send a request already counted by the budget, and record it. An unexpected error is raised on, with the
        worst case counted as spent: it may have been paid for."""
        seen: dict[str, Any] = {}
        token = _SEEN.set(seen)
        cost, used, ran = row.worst_usd, None, True
        started = time.perf_counter()
        try:
            answer = await self.client.invoke(asked.request)
        except ModelCallFailure as failure:
            row.error_class = type(failure).__name__
            row.error_code, row.status = seen.get("error_code"), seen.get("status")
            if row.error_code == "ThrottlingException" or row.status == 429:
                row.outcome = "429"
            elif failure.timed_out:  # the core's word for "it may have run": a dropped connection is one too
                lost = seen.get("transport_error")
                row.error_class = lost or row.error_class
                row.outcome = "timed_out" if lost in (None, ReadTimeoutError.__name__) else "dropped"
            elif type(failure).__name__ == "ServiceBusy":
                row.outcome = "busy"
            if not failure.timed_out:
                cost, ran = 0.0, False  # refused before it ran
        else:
            used = (answer.input_tokens, answer.output_tokens)
            row.input_tokens, row.output_tokens = used
            cost = self.prices[row.role].cost(*used)
            row.stop_reason, row.thinking_tokens = seen.get("stop_reason"), seen.get("thinking_tokens")
            _checked(row, asked, answer.output, self.reasons)
        finally:
            row.latency_s = round(time.perf_counter() - started, 3)
            row.cost_usd = cost
            _SEEN.reset(token)
            self.budget.settle(row.worst_usd, cost)
            if limiter is not None and reservation is not None:
                if used is not None:
                    limiter.settle(reservation, input_tokens=used[0], output_tokens=used[1], now=clock())
                elif ran:
                    limiter.charge(reservation, clock())
                else:
                    limiter.release(reservation)
        return self.keep(row)

    async def limited(self, kind: str, role: str, asked: Asked, limiter: TokenLimiter) -> Row:
        row = self.row(kind, role, asked)
        self.budget.take(row.worst_usd)
        waiting = clock()
        while True:
            admitted = limiter.admit(asked.quota_input, asked.request.max_tokens, clock())
            if admitted.reservation is not None:
                break
            if admitted.wait_seconds is None:
                self.budget.calls -= 1
                self.budget.settle(row.worst_usd, 0.0)
                row.outcome = "never_admitted"
                return self.keep(row)
            await sleep(admitted.wait_seconds)
        row.limiter_wait_s = round(clock() - waiting, 3)
        return await self.send(row, asked, limiter, admitted.reservation)

    async def count_probe(self, role: str, asked: Asked) -> None:
        """Whether the token-count call works here. It costs nothing, and is one of the calls."""
        row = self.row("probe_token_count", role, asked)
        row.worst_usd = 0.0
        self.budget.take(0.0)
        request = asked.request
        shape = request_shape(
            request.model_id, request, tool=bedrock_live.TOOL_NAME, families=self.settings.model_families
        )
        params = bedrock_live._params(request, shape)
        counted = {k: params[k] for k in ("messages", "system", "toolConfig", "additionalModelRequestFields")}
        started = time.perf_counter()
        try:
            reply = await asyncio.to_thread(
                self.client.client.count_tokens, modelId=request.model_id, input={"converse": counted}
            )
        except ClientError as exc:
            row.error_class = type(exc).__name__
            row.error_code, row.status = _refusal(exc).values()
        except BotoCoreError as exc:
            row.error_class = type(exc).__name__
        else:
            row.outcome, row.input_tokens = "accepted", int(reply.get("inputTokens", 0))
        row.latency_s = round(time.perf_counter() - started, 3)
        self.keep(row)

    async def burst(self, role: str, asked: Asked) -> None:
        """`BURST` requests at once, past the limiter on purpose. Each is counted before any is sent."""
        rows: list[Row] = []
        bound: BoundReached | None = None
        for _ in range(BURST):
            row = self.row("burst", role, asked)
            try:
                self.budget.take(row.worst_usd)
            except BoundReached as reached:
                bound = reached
                break
            rows.append(row)
        for found in await asyncio.gather(*(self.send(row, asked) for row in rows), return_exceptions=True):
            if isinstance(found, BaseException):
                raise found
        if bound is not None:
            raise bound

    def not_run(self, role: str, why: str) -> None:
        print(f"{role}: {why}", file=sys.stderr)
        if any(
            row.role == role and row.kind != "probe_token_count" and row.input_tokens is not None for row in self.rows
        ):
            self.answered[role]["stopped"] = why  # it answered, and what it answered is in the report
        else:
            self.answered[role] = {"run": False, "why": why}
        self.write()

    async def model(self, role: str, model_id: str) -> None:
        cap = self.sizes.output_cap
        limiter = TokenLimiter.from_settings(self.settings)  # each model has its own quota
        one = build(self.about, model_id, ARMS[0], 0, cap)
        try:
            check_model(self.settings, model_id)  # before anything, the token count included (rule 5)
            request_shape(model_id, one.request, tool=bedrock_live.TOOL_NAME, families=self.settings.model_families)
        except ModelNotAllowed:
            return self.not_run(role, NOT_ALLOWED)
        except ModelUnavailable:
            return self.not_run(role, NO_SHAPE)
        await self.count_probe(role, one)
        probe = await self.limited("probe_output_cap", role, build(self.about, model_id, 1, 0, PROBE_CAP), limiter)
        if probe.error_class == ModelUnavailable.__name__:
            return self.not_run(role, NOT_OFFERED)
        if probe.outcome not in ("429", "busy", "timed_out", "dropped", "error", "never_admitted"):
            probe.outcome = "accepted"  # the question was whether the cap is taken, not what the answer said
            self.write()
        for entries in ARMS:
            for repeat in range(self.repeats):
                row = await self.limited("arm", role, build(self.about, model_id, entries, repeat, cap), limiter)
                if row.error_class == ModelUnavailable.__name__:
                    return self.not_run(role, NOT_OFFERED)
        await self.burst(role, one)

    async def run(self) -> None:
        # The calls are blocking ones, on threads: a small machine's default pool would hold part of a burst back.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=BURST))
        self.write()
        try:
            for role, model_id in self.models.items():
                if model_id is not None:
                    await self.model(role, model_id)
            self.incomplete = _incomplete(self.rows, self.answered)
            self.done = True
        except BoundReached as reached:
            self.stopped = str(reached)
        except Exception as problem:  # never its message: it can quote the request
            self.failed = type(problem).__name__
        finally:
            self.write()


# The command ---------------------------------------------------------------------------------------------


def add_arguments(group: argparse._ArgumentGroup) -> None:
    """The options of its own; `--confirm-paid`, `--max-calls` and `--out` are shared with the other live check."""
    group.add_argument("--dry-run", action="store_true", help="print the planned calls and worst-case cost only")
    group.add_argument("--max-usd", type=float, help="nothing is sent that could take the spend past this")
    group.add_argument(
        "--price", action="append", default=[], metavar="ROLE=IN,OUT", help="US dollars a million tokens, per role"
    )
    group.add_argument("--price-source", help="where the prices were read, and when")
    group.add_argument("--repeats", type=int, default=REPEATS, help="requests an arm")
    group.add_argument("--issues", type=int, help="issues in a request; default and most: the job's group size")


def _prices(given: Sequence[str]) -> dict[str, Price]:
    found = {}
    for item in given:
        role, _, amounts = item.partition("=")
        try:
            into, out = (float(part) for part in amounts.split(","))
        except ValueError:
            raise ConfigError("--price must be ROLE=IN,OUT, such as sonnet=IN,OUT in dollars") from None
        if role not in ROLES or not (0 < into < float("inf") and 0 < out < float("inf")):
            raise ConfigError(f"--price needs a role of {' or '.join(ROLES)} and two amounts above 0")
        found[role] = Price(into, out)
    return found


def _models(settings: AiSettings) -> dict[str, str | None]:
    """Sonnet as the cell names it. Haiku: the first of the cell's model IDs, lane models included, whose family
    says so; no ID is written here."""
    listed = (*settings.models.values(), *(lane.model_id for lane in settings.lanes.lanes.values()))
    haiku = next((m for m in listed if (model_family(m, settings.model_families) or "").startswith("haiku")), None)
    return {"sonnet": settings.models.get("sonnet"), "haiku": haiku}


def _plan(args: argparse.Namespace, prices: Mapping[str, Price], sizes: FocusBatchSettings, issues: int) -> None:
    about = material(issues)
    total_calls, total_usd = 0, 0.0
    print(f"planned calls, {len(about.issues)} issues a request, no request sent:")
    for role in ROLES:
        price = prices.get(role)
        lines = [("token count probe", 0, 1, 1), (f"output cap probe {PROBE_CAP}", PROBE_CAP, 1, 1)]
        lines += [(f"arm {n} entries", sizes.output_cap, n, args.repeats) for n in ARMS]
        lines += [(f"burst of {BURST}, 1 entry", sizes.output_cap, 1, BURST)]
        print(f"{role}:")
        for name, cap, entries, times in lines:
            arm = name.startswith("arm")  # each arm request takes the next entries; a probe and a burst the first
            sent = [build(about, role, entries, n if arm else 0, cap or 1) for n in range(times)]
            usd = sum(price.cost(a.most_input, cap) for a in sent) if price and cap else 0.0
            total_calls += times
            total_usd += usd
            cost = f", worst ${usd:.4f}" if price else ""
            estimate = max(a.estimated_input for a in sent)
            print(f"  {name}: {times} requests, about {estimate} input tokens each, output cap {cap}{cost}")
    print(f"total: {total_calls} requests (haiku only when the cell config has a model id for it)")
    if all(role in prices for role in ROLES):
        print(f"worst-case cost: ${total_usd:.4f}; prices from: {args.price_source or 'not stated'}")
    else:
        print("worst-case cost: give --price for each role to have it worked out")


def command(args: argparse.Namespace, env: Mapping[str, str] | None) -> int:
    source = dict(os.environ if env is None else env)
    try:
        prices = _prices(args.price)
        sizes = focus_batch_settings(source)
        issues = sizes.group_size if args.issues is None else args.issues
        if not 1 <= issues <= sizes.group_size or args.repeats < 1:
            raise ConfigError(f"--issues must be 1 to {sizes.group_size} and --repeats at least 1")
        if args.scratch_dir is not None:
            raise ConfigError("it takes no database: --scratch-dir is not one of its options")
        if args.dry_run:
            _plan(args, prices, sizes, issues)
            return 0
        if not args.confirm_paid:
            raise ConfigError("it makes paid model calls: it runs only with --confirm-paid")
        needed = {
            "--max-calls": args.max_calls,
            "--max-usd": args.max_usd is not None,
            "--out": args.out,
            "--price": prices,
            "--price-source": args.price_source,
        }
        if missing := [flag for flag, value in needed.items() if not value]:
            raise ConfigError(f"it needs {' '.join(missing)}")
        if not (math.isfinite(args.max_usd) and args.max_usd > 0):
            raise ConfigError("--max-usd must be an amount above 0")
        out: Path = args.out
        taken = (out, out.with_suffix(".md"))
        if out.suffix != ".json" or any(p.exists() for p in taken) or not os.access(out.parent, os.W_OK):
            raise ConfigError("--out must be a new .json file, with no .md beside it, in a folder that can be written")
        settings = ai_settings(source)
        models = _models(settings)
        if unpriced := [role for role, model in models.items() if model and role not in prices]:
            raise ConfigError(f"--price is not given for {' '.join(unpriced)}")
        about = material(issues)
        client = live_client(settings, source)
    except (ConfigError, ValueError) as problem:
        print(f"{TASK_NAME} cannot run: {problem}", file=sys.stderr)
        return CANNOT_RUN
    for name in [n for n in os.environ if n.startswith(REMOVED_VARIABLES)]:
        del os.environ[name]  # nothing in this run may reach the app's own database or services
    if models["haiku"] is None:
        print("haiku: the cell config has no model id for it, so only sonnet is run")
    if settings.primary_provider != "bedrock":
        print("the direct API is not measured: these are the cell's Bedrock models")
    run = Benchmark(
        settings=settings,
        client=client,
        about=about,
        models=models,
        prices=prices,
        price_source=args.price_source,
        budget=Budget(args.max_calls, args.max_usd),
        repeats=args.repeats,
        out=out,
        sizes=sizes,
    )
    asyncio.run(run.run())
    print(
        f"calls sent={run.budget.calls} spent=${run.budget.spent:.4f} stopped={run.stopped or '-'}"
        f" failed={run.failed or '-'} report={out}"
    )
    if run.incomplete:
        print(f"incomplete: {run.incomplete}")
    return 0 if run.done and not run.incomplete else 1
