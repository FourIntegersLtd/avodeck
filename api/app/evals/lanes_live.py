"""A live run: the real `process_bundle` job over the synthetic corpus, OCR recorded, on the scratch database,
against the direct Anthropic API (synthetic data only, ADR 0036), under a money limit. Each needs the founder's yes.

    python -m app.evals.run --task lanes-live --max-pounds 20 --out FILE --scratch-dir DIR --confirm-paid
    (add --resume SAVED to carry on a stopped run: saved answers are served first, only the rest is paid for, and
    what SAVED spent counts toward the same --max-pounds)

`--pipeline v4` (the default) turns lanes, sweep and progressive readiness on; `--pipeline old` turns them off.
`--sample-pages N` reads the same N labelled pages whichever pipeline runs, so that two runs can be compared.

`--recorded` instead of `--confirm-paid` answers from the committed recordings (or `--replay FILE`, from a saved
run) and never builds a client that can reach the network. Recorded answers are written from the expected facts:
they say nothing about a live model's accuracy.

Spend bounds: only T-07b and T-07s are ever sent; before each request the money spent, plus the most this one and
every open one could cost, must fit the limit; the first request for each model, task and schema goes alone.

Request refusals (a 4xx: an empty balance arrives as one) stop the run after `REFUSALS_IN_A_ROW`, or past
`REFUSAL_SHARE` of the requests, and are asked again by --resume. A saved file is resumed once: FILE.resumed names
the file that carried it on. A resumed file's header names that one, and holds its answers and charges only once a
"carried" line follows them: without it the copy was cut short, and the file it came from is the one to resume.

FILE is one JSON object a line: a header, each answer as it arrives (requests as hashes), what the job stored, and
the figures. A crash or a stop keeps every answer already paid for. FILE.spend notes each call before it is sent
and what it was charged, so a call that never came back still counts. Only counts are printed (rule 6).

Pages are sent in a fixed shuffled order, so a run that stops early has read a fair sample.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import (
    BedrockClient,
    ModelRequest,
    ModelRequestRefused,
    ModelResponse,
    ModelUnavailable,
)
from app.core.ai.kit import AiKit
from app.core.ai.provenance import atoms
from app.core.ai.strict import from_strict
from app.core.config import ANTHROPIC_ENDPOINT, ConfigError, CostGuard, ai_settings
from app.core.errors import ProcessingPaused
from app.core.packs import default_library
from app.evals import lanes_report, live_sample, miss_profile
from app.evals.extraction_live import (
    BUNDLE,
    CODES,
    EVAL,
    NEEDS_CLOUD,
    Scratch,
    Source,
    _bundle_source,
    _check_out,
    _expected,
    _merged,
    _scratch_from,
    check_scratch_dsn,
)
from app.features.pipeline import dates, lane_report, lanes, progressive, repo

TASKS = ("T-07b", "T-07s")
PRICED_ON = "2026-12-10"  # Anthropic's first-party list prices, US dollars per million tokens (prompts up to 100k)
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-4-6": (3.00, 15.00)}
CACHE_WRITE, CACHE_READ = 1.25, 0.10  # times the input price
USD_PER_GBP = 1.25  # assumed, not looked up: set low, so the pounds limit stops early rather than late
LANE_OF = {"claude-haiku-5-5": "lane1", "claude-sonnet-4-6": "lane2"}
# This run samples more pages than the default, so that router recall has `lanes_report.MIN_SAMPLE` to stand on.
QA_SAMPLE_RATE = "0.1"
SEND_SEED = "lanes-live"
REFUSALS_IN_A_ROW = 5
REFUSAL_SHARE, REFUSAL_MINIMUM = 0.02, 100  # the share is looked at once this many requests are sent
_OVERHEAD = 2000  # tokens the API adds for the tool and framing, generously
_LANE_NUMBERS = {
    "INPUT_TPM": 10_000_000, "RPM": 1000, "CONCURRENCY": 50, "BURST": 50, "MAX_TOKENS_BATCH": 16000,
    "MAX_TOKENS_SWEEP": 8000, "MAX_TOKENS_RETRY": 32000, "MAX_RESERVATION": 1_000_000, "MAX_IN_FLIGHT": 5_000_000,
}  # fmt: skip
# What the caller's environment may tune; everything else the run uses is fixed here.
_THRESHOLDS = re.compile(r"^(LANE_[A-Z_]+|SWEEP_BATCH_REGIONS|AI_EXTRACTION_BATCH_SIZE|AI_ENTRY_COVERAGE_FLOOR)$")


def run_env(
    caller: Mapping[str, str], *, limit_usd: float = 25.0, pages: int = 900, pipeline: str = "v4"
) -> dict[str, str]:
    """The cell this run pretends to be; `pipeline` "old" turns both of the new pipeline's switches off. Its
    Bedrock and Azure names are placeholders that are never contacted.

    The case's token allowance is set past all the tokens `limit_usd` could buy at the cheapest price, so the
    money limit is the only thing that stops the run."""
    cheapest = min(into for into, _ in PRICES.values()) * CACHE_READ / 1e6
    multiple = math.ceil(limit_usd / cheapest / (CostGuard.expected_tokens_per_page * max(pages, 1))) + 1
    env = {
        "REGION": "uk",
        "AWS_REGION": "eu-west-2",
        "BEDROCK_SONNET_MODEL_ID": "anthropic.claude-sonnet-eval-v1:0",
        "BEDROCK_OPUS_MODEL_ID": "anthropic.claude-opus-eval-v1:0",
        "BEDROCK_ENDPOINT": "https://bedrock-runtime.eu-west-2.amazonaws.com",
        "AZURE_DI_ENDPOINT": "https://eval.cognitiveservices.azure.com",
        "AZURE_SPEECH_ENDPOINT": "wss://uksouth.stt.speech.microsoft.com",
        "AI_ENDPOINT_ALLOW_LIST": "bedrock-runtime.eu-west-2.amazonaws.com,eval.cognitiveservices.azure.com,"
        "uksouth.stt.speech.microsoft.com",
        "AI_COST_GUARD_MULTIPLE": str(multiple),
        "AI_MIN_EXPECTED_PAGES": str(max(pages, 1)),
        "LANE_QA_SAMPLE_RATE": QA_SAMPLE_RATE,
    }
    for lane, name in ((1, "haiku"), (2, "sonnet")):
        env[f"BEDROCK_LANE{lane}_MODEL_ID"] = f"anthropic.claude-{name}-lane{lane}-eval-v1:0"
        env.update({f"BEDROCK_LANE{lane}_{k}": str(v) for k, v in _LANE_NUMBERS.items()})
    env.update({k: v for k, v in caller.items() if _THRESHOLDS.match(k)})
    switch = "0" if pipeline == "old" else "1"
    env.update(PIPELINE_LANES=switch, PIPELINE_PROGRESSIVE_READY=switch, AI_PRIMARY_PROVIDER="anthropic")
    env["ANTHROPIC_API_KEY"] = "not-a-key"  # the settings ask for one; a paid client is given the real one directly
    return env


def send_order(pages: Sequence[Any]) -> list[Any]:
    """The order pages are read in: shuffled, the same way every run."""
    out = list(pages)
    random.Random(SEND_SEED).shuffle(out)
    return out


# --- money -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Usage:
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0


def cost_usd(model: str, usage: Usage) -> float:
    into, out = PRICES[model]
    cached = usage.cache_write * CACHE_WRITE + usage.cache_read * CACHE_READ
    return ((usage.input + cached) * into + usage.output * out) / 1e6


def worst_cost_usd(request: ModelRequest) -> float:
    """A token is at least a byte, so the bytes sent bound the input; the schema is counted twice because its
    strict form is longer; all of it is priced as a cache write, and the answer as `max_tokens`."""
    schema = json.dumps(dict(request.schema), default=str)
    context = json.dumps(dict(request.context), default=str)
    sent = sum(len(t.encode()) for t in (request.system, context, request.text, schema, schema))
    return cost_usd(request.model_id, Usage(cache_write=sent + _OVERHEAD, output=request.max_tokens))


class Meter:
    def __init__(self, limit_usd: float, *, spent: float = 0.0) -> None:
        self.limit = limit_usd
        self.spent = self.peak = spent
        self.reserved = 0.0
        self.stopped: str | None = None
        self._changed = asyncio.Condition()

    async def reserve(self, amount: float) -> bool:
        """Room for a call that could cost `amount`. Waits while only the open calls' worst stands in the way."""
        async with self._changed:
            while self.stopped is None:
                if self.spent + amount > self.limit:
                    self.stopped = "money_limit"
                    self._changed.notify_all()
                elif self.spent + self.reserved + amount <= self.limit:
                    self.reserved += amount
                    self.peak = max(self.peak, self.spent + self.reserved)
                    return True
                else:
                    await self._changed.wait()
            return False

    async def settle(self, reserved: float, actual: float) -> None:
        async with self._changed:
            self.reserved -= reserved
            self.spent += actual
            self._changed.notify_all()


# --- saving ------------------------------------------------------------------------------------------


class Saver:
    def __init__(self, path: Path) -> None:
        self._file = path.open("x")

    def write(self, record: Mapping[str, Any]) -> None:
        self._file.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self) -> None:
        self._file.close()


def read_lines(path: Path) -> Iterator[dict[str, Any]]:
    """Every whole line of a saved run: a line cut short by a crash is passed over."""
    for line in path.read_text().splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        yield record


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _mapping_sha(value: Mapping[str, Any]) -> str:
    return _sha(json.dumps(dict(value), sort_keys=True, default=str))


def request_id(request: ModelRequest) -> str:
    parts = (
        request.model_id, str(request.task_id), _sha(request.system), _mapping_sha(request.context),
        _sha(request.text), _mapping_sha(request.schema), str(request.max_tokens),
    )  # fmt: skip
    return _sha("\x1f".join(parts))


# --- the spend ledger --------------------------------------------------------------------------------


def ledger_path(out: Path) -> Path:
    return out.with_name(out.name + ".spend")


class Ledger:
    """What a run has spent: each call noted before it is sent, with the most it could cost, and again with what it
    was charged. `carried` is what the run being resumed had spent."""

    def __init__(self, out: Path, carried: float = 0.0) -> None:
        self._saver = Saver(ledger_path(out))
        self._saver.write({"carried": carried})
        self._calls = 0

    def sent(self, worst: float) -> int:
        self._calls += 1
        self._saver.write({"call": self._calls, "worst": worst})
        return self._calls

    def settled(self, call: int, charged: float) -> None:
        self._saver.write({"call": call, "charged": charged})


def spent_usd(out: Path) -> float:
    """What the run saved at `out` spent: a call with no charge noted counts at its worst."""
    carried, calls = 0.0, dict[int, float]()
    for line in read_lines(ledger_path(out)):
        if "carried" in line:
            carried = line["carried"]
        else:
            calls[line["call"]] = float(line["charged"] if "charged" in line else line["worst"])
    return carried + sum(calls.values())


def resumed_path(saved: Path) -> Path:
    return saved.with_name(saved.name + ".resumed")


def check_not_resumed(saved: Path) -> None:
    if resumed_path(saved).exists():
        newer = resumed_path(saved).read_text().strip()
        raise ValueError(f"{saved.name} was already resumed into {newer}: resume that one, or its spend is forgotten")


def check_carried(saved: Path) -> None:
    """A resumed file whose copy was cut short is missing answers that would be paid for again."""
    records = read_lines(saved)
    older = next(records, {}).get("carried_from")
    if older and not any(x.get("type") == "carried" for x in records):
        raise ValueError(f"{saved.name} was not carried whole from {older}: resume {older} instead")


def mark_resumed(saved: Path, newer: Path) -> None:
    check_not_resumed(saved)
    with resumed_path(saved).open("x") as marker:
        marker.write(f"{newer}\n")


def _unused(record: Mapping[str, Any]) -> dict[str, Any]:
    """How many saved answers a replay never asked for, on a charge that is for those."""
    return {"unused": record["unused"]} if record.get("unused") else {}


def _charge_of(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "lane": LANE_OF.get(record.get("model", "")),
        "pounds": record["charged_usd"] / USD_PER_GBP,
        "pages": [no for no, _ in record.get("pages") or []],
        **_unused(record),
    }


def failed_charges(path: Path) -> list[dict[str, Any]]:
    """What a saved run was charged for calls that gave no answer: {lane, pounds, pages}."""
    return [_charge_of(x) for x in read_lines(path) if x.get("type") == "failed" and x.get("charged_usd")]


def _unrecorded(path: Path, spent: float) -> float:
    """Pounds the run at `path` spent that no line of it names: calls that never came back."""
    named = sum(x.get("pounds", 0.0) for x in read_lines(path) if x.get("type") == "answer")
    left = spent / USD_PER_GBP - named - sum(c["pounds"] for c in failed_charges(path))
    return left if left > 1e-6 else 0.0


def _lost_charges(path: Path, spent: float) -> list[dict[str, Any]]:
    lost = _unrecorded(path, spent)
    return [{"lane": None, "pounds": lost, "pages": []}] if lost else []


def replay_charges(path: Path) -> list[dict[str, Any]]:
    """The charges of a saved run that a replay of its answers does not work out again."""
    return failed_charges(path) + _lost_charges(path, spent_usd(path))


# --- saved answers -----------------------------------------------------------------------------------

_PAGE = re.compile(r"^=== PAGE (\d+) ===$", re.MULTILINE)
_REGION_PAGE = re.compile(r"^p(\d+)w\d+:", re.MULTILINE)  # a sweep question names its regions by word id
_PLACEHOLDER = re.compile(r"\[([A-Z][A-Z_]*)_\d+\]")


def _blocks(request: ModelRequest) -> list[tuple[int, str]]:
    """T-07b's pages, each with its own text. Empty for any other task."""
    if request.task_id != "T-07b":
        return []
    parts = _PAGE.split(request.text)
    return [(int(parts[i]), parts[i + 1].strip("\n")) for i in range(1, len(parts), 2)]


def _page_key(request: ModelRequest, block: str) -> str:
    """One page's question, whatever batch it is asked in: placeholders are numbered across a batch, and the batch
    decides the schema and `max_tokens`, so none of the three is part of it."""
    parts = (
        request.model_id, str(request.task_id), _sha(request.system), _mapping_sha(request.context),
        _sha(_PLACEHOLDER.sub(r"[\1]", block)),
    )  # fmt: skip
    return _sha("\x1f".join(parts))


def _share(total: int, among: int, place: int) -> int:
    return total // among + (1 if place < total % among else 0)


def _takes_value(schema: Mapping[str, Any]) -> bool:
    at: Any = schema
    for step in ("properties", "pages", "items", "properties", "facts", "items", "properties", "fields", "items"):
        at = at.get(step) if isinstance(at, Mapping) else None
    return at is None or "value" in at.get("properties", {})


def _fitted(page: dict[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    """A saved page's answer for this request's shape: a batch without handwriting takes no written `value`."""
    if _takes_value(schema):
        return page
    facts = [
        {**f, "fields": [{k: v for k, v in x.items() if k != "value"} for x in f.get("fields") or []]}
        for f in page.get("facts") or []
    ]
    return {**page, "facts": facts}


@dataclass(frozen=True)
class Served:
    """What the saved run can say to one request, and the part of it the saved run never answered."""

    found: bool
    output: dict[str, Any]
    usage: Usage
    seconds: float
    pages: list[tuple[int, str]]
    missing: ModelRequest | None


class Saved:
    """A saved run's answers: T-07b's page by page, anything else by the whole request. The nth ask of one gets
    the nth answer."""

    def __init__(self, path: Path, *, resume: bool = False) -> None:
        self.answers: dict[str, list[tuple[Any, Usage, float]]] = collections.defaultdict(list)
        self.asked: collections.Counter[str] = collections.Counter()
        self._from: dict[str, tuple[str, list[int]]] = {}  # the model that answered a question, and its page
        self.path = path
        for record in read_lines(path):
            # A model's own refusal is its answer. A request it turned away is asked again by a resume; a replay,
            # which asks nothing, reads it as the run did.
            refused = record.get("type") == "failed" and (
                record.get("refused") or (not resume and record.get("request_refused"))
            )
            if record.get("type") != "answer" and not refused:
                continue
            usage = Usage() if refused else Usage(**record["usage"])  # a refusal's charge stays on its own line
            pages = record.get("pages") or []
            output = {} if refused else record["output"]
            model = str(record.get("model", ""))
            if not pages:
                self._from[record["key"]] = (model, [])
                self.answers[record["key"]].append((output, usage, record.get("seconds", 0.0)))
                continue
            by_page = {p.get("page_no"): p for p in output.get("pages") or []}
            n = len(pages)
            for place, (page_no, key) in enumerate(pages):
                own = Usage(**{name: _share(value, n, place) for name, value in asdict(usage).items()})
                self._from[key] = (model, [page_no])
                self.answers[key].append((by_page.get(page_no), own, record.get("seconds", 0.0) / n))

    def _next(self, key: str, repeat: bool) -> tuple[Any, Usage, float] | None:
        own = self.answers.get(key)
        if not own or (not repeat and self.asked[key] >= len(own)):
            return None
        found = own[min(self.asked[key], len(own) - 1)]
        self.asked[key] += 1
        return found

    def unused_charges(self) -> list[dict[str, Any]]:
        """What the saved run paid for answers nobody has asked for: {lane, pounds, pages, unused}. A replay
        that accepts an answer the run refused never asks for the second one."""
        out = []
        for key, own in self.answers.items():
            model, pages = self._from[key]
            left = [cost_usd(model, usage) for _, usage, _ in own[self.asked[key] :] if usage != Usage()]
            if left:
                pounds = sum(left) / USD_PER_GBP
                out.append({"lane": LANE_OF.get(model), "pounds": pounds, "pages": pages, "unused": len(left)})
        return out

    def take(self, request: ModelRequest, *, repeat: bool) -> Served:
        blocks = _blocks(request)
        if not blocks:
            whole = self._next(request_id(request), repeat)
            if whole is None:
                return Served(False, {}, Usage(), 0.0, [], request)
            return Served(True, from_strict(whole[0], request.schema), whole[1], whole[2], [], None)
        pages: list[dict[str, Any]] = []
        taken: list[tuple[int, str]] = []
        left: list[tuple[int, str]] = []
        used, seconds = Usage(), 0.0
        for page_no, block in blocks:
            key = _page_key(request, block)
            found = self._next(key, repeat)
            if found is None:
                left.append((page_no, block))
                continue
            output, usage, took = found
            taken.append((page_no, key))
            used = Usage(**{name: value + getattr(usage, name) for name, value in asdict(used).items()})
            seconds += took
            if output is not None:
                pages.append({**_fitted(output, request.schema), "page_no": page_no})
        text = "\n\n".join(f"=== PAGE {no} ===\n{block}" for no, block in left)
        missing = (replace(request, text=text) if taken else request) if left else None
        # A run saved before the direct client did this holds `null` for what was left out.
        output = from_strict({"pages": pages}, request.schema) if taken else {}
        return Served(bool(taken), output, used, seconds, taken, missing)


# --- the metered client ------------------------------------------------------------------------------


@dataclass
class _Call:
    first: bool
    requests: int = 0
    usage: Usage | None = None
    seconds: float | None = None


_CALL: ContextVar[_Call | None] = ContextVar("lanes_live_call", default=None)


class _Watched:
    """The SDK's stream, noting the tokens its final message reports (cached ones too)."""

    def __init__(self, inner: Any, call: _Call | None) -> None:
        self.inner, self.call = inner, call

    async def __aenter__(self) -> _Watched:
        self.stream = await self.inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self.inner.__aexit__(*exc)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)

    async def get_final_message(self) -> Any:
        reply = await self.stream.get_final_message()
        if self.call is not None:
            used = reply.usage
            self.call.usage = Usage(
                int(used.input_tokens),
                int(used.output_tokens),
                int(getattr(used, "cache_creation_input_tokens", 0) or 0),
                int(getattr(used, "cache_read_input_tokens", 0) or 0),
            )
        return reply


class MeteredClient:
    """Any model client, held to the two tasks, the priced models, the money limit and the first-call check, with
    every answer saved as it arrives. With `resume`, what that run saved is served first and not paid for."""

    def __init__(
        self,
        inner: BedrockClient,
        meter: Meter,
        saver: Saver,
        ledger: Ledger | None = None,
        *,
        resume: Saved | None = None,
        header: Mapping[str, Any] | None = None,
        plain_resend: bool = False,
    ) -> None:
        self.inner, self.meter, self.saver = inner, meter, saver
        # The old pipeline's schema is over strict mode's limits: as in production, its first call is refused (a
        # free 400) and sent again without strict. The lanes' schemas are within them, so there a refusal stops it.
        self.plain_resend = plain_resend
        self.ledger, self.resume = ledger, resume
        self.endpoint = inner.endpoint
        self.records: list[dict[str, Any]] = []
        self.texts: list[str] = []
        self.not_sent: collections.Counter[str] = collections.Counter()
        self.refused = 0
        self.failed: list[dict[str, Any]] = []  # charged calls that gave no answer
        self._sent = self._refusals = self._in_a_row = 0
        self._running = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._proven: set[tuple[str, str, str]] = set()
        self._first: dict[tuple[str, str, str], asyncio.Lock] = collections.defaultdict(asyncio.Lock)
        if isinstance(inner, LiveAnthropic):
            self._watch(inner)
        if header is not None:  # the first line: what --resume reads the file's kind from
            self.saver.write(header)
        if resume is not None:
            self._carry(resume.path)

    def _carry(self, path: Path) -> None:
        """Every answer and charge of the run being resumed, on disk in this file before anything is asked, so a
        resume that stops at once loses nothing."""
        for record in read_lines(path):
            if record.get("type") == "answer":
                self.saver.write({**record, "served": True})
                self.records.append({k: v for k, v in record.items() if k not in ("type", "output", "served")})
            elif record.get("type") == "failed" and record.get("refused"):  # the model's answer, and its charge
                self.saver.write(record)
                if record.get("charged_usd"):
                    self.failed.append(_charge_of(record))
            elif record.get("type") == "failed" and record.get("charged_usd"):
                self.carry_charge(_charge_of(record))
        if ledger_path(path).is_file():
            for charge in _lost_charges(path, spent_usd(path)):
                self.carry_charge(charge)
        self.saver.write({"type": "carried"})

    def carry_charge(self, charge: Mapping[str, Any]) -> None:
        model = next((m for m, lane in LANE_OF.items() if lane == charge["lane"]), "")
        pages = [(no, "") for no in charge["pages"]]
        usd = charge["pounds"] * USD_PER_GBP
        line = {"type": "failed", "model": model, "charged_usd": usd, "pages": pages, "carried": True}
        self.saver.write({**line, **_unused(charge)})
        self.failed.append(dict(charge))

    def _watch(self, client: LiveAnthropic) -> None:
        messages = client.client.messages
        send = messages.stream

        def stream(**params: Any) -> Any:
            call = _CALL.get()
            if call is not None:
                call.requests += 1
                if call.requests > 1 and call.first and not self.plain_resend:  # the client resends a refused schema
                    self.meter.stopped = "first_call_refused"
                    raise ProcessingPaused("model_unavailable")
            return _Watched(send(**params), call)

        messages.stream = stream  # type: ignore[method-assign]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id not in TASKS:
            self.not_sent[str(request.task_id)] += 1
            return ModelResponse(output={}, input_tokens=0, output_tokens=0, model_id=request.model_id)
        if request.model_id not in PRICES:
            raise ValueError("only a priced model may be sent to")
        if self.resume is None:
            return await self._send(request)
        served = self.resume.take(request, repeat=False)
        if served.missing is None:
            self.texts.append(request.text)
            return _response(request, served.output, served.usage)
        rest = await self._send(served.missing)
        if not served.found:
            return rest
        output = {"pages": served.output["pages"] + list(rest.output.get("pages") or [])}
        return ModelResponse(
            output=output,
            input_tokens=served.usage.input + rest.input_tokens,
            output_tokens=served.usage.output + rest.output_tokens,
            model_id=request.model_id,
        )

    async def _send(self, request: ModelRequest) -> ModelResponse:
        pair = (request.model_id, str(request.task_id), _mapping_sha(request.schema))
        if pair not in self._proven:
            async with self._first[pair]:
                if pair not in self._proven:
                    return await self._one(request, pair, first=True)
        return await self._one(request, pair, first=False)

    def _note_failed(self, request: ModelRequest, charged: float) -> None:
        if charged:
            pages = [no for no, _ in _blocks(request)]
            self.failed.append({"lane": LANE_OF[request.model_id], "pounds": charged / USD_PER_GBP, "pages": pages})

    def _may_go_on(self) -> bool:
        """Count a request refusal. An empty balance refuses every page: stop while a resume can still ask them."""
        self._refusals += 1
        self._in_a_row += 1
        share = self._sent >= REFUSAL_MINIMUM and self._refusals > REFUSAL_SHARE * self._sent
        if self._in_a_row >= REFUSALS_IN_A_ROW or share:
            self.meter.stopped = self.meter.stopped or "request_refusals"
        return self.meter.stopped != "request_refusals"

    async def _halt(self) -> ModelResponse:
        await self._idle.wait()  # pausing the job cancels its other calls: let the paid ones finish and be saved
        raise ProcessingPaused("model_unavailable")

    async def _one(self, request: ModelRequest, pair: tuple[str, str, str], *, first: bool) -> ModelResponse:
        worst = worst_cost_usd(request)
        if not await self.meter.reserve(worst):
            return await self._halt()
        number = self.ledger.sent(worst) if self.ledger else 0
        self._sent += 1
        call = _Call(first=first)
        token = _CALL.set(call)
        started = time.monotonic()
        self._running += 1
        self._idle.clear()
        self.texts.append(request.text)
        charged = 0.0
        head = {
            "key": request_id(request),
            "task": request.task_id,
            "model": request.model_id,
            "pages": [(no, _page_key(request, block)) for no, block in _blocks(request)],
        }
        try:
            try:
                answer = await self.inner.invoke(request)
            except ProcessingPaused:
                pass
            except (ModelRequestRefused, ModelUnavailable) as failure:
                usage = call.usage or Usage()
                charged = _charge(request, call, failure, worst)
                status = getattr(failure, "status", None)
                unavailable = isinstance(failure, ModelUnavailable)
                turned_away = not unavailable and status is not None and 400 <= status < 500
                declined = getattr(failure, "error_code", None) == "refusal"  # the model's own stop reason
                stops = unavailable or (first and turned_away)  # unknown model, bad key or bad parameter
                # The provider's type and short code, never its message.
                failed: dict[str, Any] = {"type": "failed", **head, "failure": type(failure).__name__}
                failed.update({k: getattr(failure, k, None) for k in ("status", "error_type", "error_code")})
                failed.update(
                    usage=asdict(usage),
                    refused=declined,
                    request_refused=turned_away and not stops,
                    charged_usd=charged,
                )
                self.saver.write(failed)
                self._note_failed(request, charged)
                if first and stops:
                    self.meter.stopped = "first_call_refused"
                elif stops or (first and not turned_away and not declined):  # a first answer broke: the job's own
                    raise
                else:  # one page that got no answer fails alone, unless refusals pile up
                    if declined:
                        self._proven.add(pair)
                        self._in_a_row = 0
                    self.refused += 1
                    if not turned_away or self._may_go_on():
                        return _response(request, {}, usage)
            except BaseException as failure:
                charged = _charge(request, call, failure, worst)
                self.saver.write({"type": "failed", **head, "failure": type(failure).__name__, "charged_usd": charged})
                self._note_failed(request, charged)
                raise
            else:
                usage = call.usage or Usage(answer.input_tokens, answer.output_tokens)
                seconds = call.seconds if call.seconds is not None else time.monotonic() - started
                charged = cost_usd(request.model_id, usage)
                self._proven.add(pair)
                self._in_a_row = 0
                record = {
                    **head,
                    "lane": LANE_OF[request.model_id],
                    "usage": asdict(usage),
                    "seconds": round(seconds, 3),
                    "pounds": charged / USD_PER_GBP,
                }
                self.records.append(record)
                self.saver.write({"type": "answer", **record, "output": answer.output})
                return answer
        finally:
            _CALL.reset(token)
            self._running -= 1
            if not self._running:
                self._idle.set()
            if self.ledger:
                self.ledger.settled(number, charged)
            await self.meter.settle(worst, charged)
        return await self._halt()


def _response(request: ModelRequest, output: dict[str, Any], usage: Usage) -> ModelResponse:
    return ModelResponse(output=output, input_tokens=usage.input, output_tokens=usage.output, model_id=request.model_id)


def _charge(request: ModelRequest, call: _Call, failure: BaseException, worst: float) -> float:
    """The reported tokens; nothing when the API turned the request away with an error status; else the whole
    reservation, for a stream that broke may well be billed."""
    if call.usage:
        return cost_usd(request.model_id, call.usage)
    status = getattr(failure, "status", None)
    return 0.0 if status is not None and status >= 400 else worst


# --- answers without the network ---------------------------------------------------------------------


class ReplayClient:
    """A saved run's answers and nothing else. A request it cannot fully answer is counted."""

    endpoint = ANTHROPIC_ENDPOINT

    def __init__(self, path: Path) -> None:
        self.saved = Saved(path)
        self.unanswered = 0
        self._answered: dict[str | None, set[int]] = collections.defaultdict(set)
        self._missed: dict[str | None, set[int]] = collections.defaultdict(set)
        self._unswept: set[int] = set()  # a page has several such questions: one answered does not cover another

    def _unasked(self, lane: str) -> set[int]:
        return self._missed[lane] - self._answered[lane]

    def never_asked(self) -> set[int]:
        """This run's page numbers whose first-lane question no saved answer covers."""
        return self._unasked("lane1")

    def not_finished(self) -> set[int]:
        """The others with a second-lane or sweep question that was needed and never answered."""
        return (self._unasked("lane2") | self._unswept) - self.never_asked()

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        served = self.saved.take(request, repeat=True)
        lane = LANE_OF.get(request.model_id)
        if served.missing is not None:  # a changed threshold asks something the run never paid for
            self.unanswered += 1
            self._missed[lane].update(no for no, _ in _blocks(served.missing))
            if request.task_id == "T-07s":
                self._unswept.update(int(no) for no in _REGION_PAGE.findall(request.text))
        self._answered[lane].update(no for no, _ in served.pages)
        if served.found and (call := _CALL.get()):
            call.usage, call.seconds = served.usage, served.seconds
        return _response(request, served.output, served.usage)


_WORD = re.compile(r"^p\d+w\d+$")


class CommittedClient:
    """The recorded one-call answers. The old pipeline gets them as they are. A lane gets them as a lane gives them:
    each field pointed at the words that print it, one entry over the whole page, and every mandatory field the
    page's words hold. No recording answers the sweep's question, so it finds nothing."""

    endpoint = ANTHROPIC_ENDPOINT

    def __init__(self, source: Source, numbers: Sequence[int]) -> None:
        self.numbers = list(numbers)  # this run's page n is the bundle's page numbers[n - 1]
        self.keys = {int(p["page"]): p["source_type"] for p in _expected("sources.json")}
        self.recordings = source.recordings / "answer"
        self.pack = pack = default_library().combine(*CODES)
        shaped = pack.extraction_rules().span_shapes
        self.mandatory = pack.extraction_rules().mandatory_fields
        self.dated = {k for k, shape in shaped.items() if shape == "date_like"}
        self.fields_of = {k["key"]: tuple(k["fields"]) for k in pack.fact_kinds()}
        self.text_fields = {
            k["key"]: [n for n, t in k["fields"].items() if t == "string" and f"{k['key']}.{n}" not in shaped]
            for k in pack.fact_kinds()
        }

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id == "T-07s":
            listed = request.text.split("\n=== REGIONS ===\n")[1].splitlines()
            output: dict[str, Any] = {
                "regions": [
                    {"candidate_id": line.split(" | ")[0], "has_fact": False, "kind": None, "entry_anchor": None,
                     "record_anchor": None, "fields": []}
                    for line in listed
                ]
            }  # fmt: skip
        else:
            parts = _PAGE.split(request.text)
            one_call = "printed_dates" in json.dumps(dict(request.schema), default=str)  # the lanes never ask for it
            output = {
                "pages": [
                    self.as_recorded(int(parts[i])) if one_call else self.page(int(parts[i]), parts[i + 1])
                    for i in range(1, len(parts), 2)
                ]
            }
        tokens = math.ceil(len(json.dumps(output)) / 4)
        # Everything that would be sent, at 4 characters a token and none of it cached, so that a recorded run's
        # cost is the estimate for a paid one.
        sent = [
            request.system,
            request.text,
            *(json.dumps(dict(m), default=str) for m in (request.context, request.schema)),
        ]
        return ModelResponse(
            output=output,
            input_tokens=math.ceil(sum(len(t) for t in sent) / 4),
            output_tokens=tokens,
            model_id=request.model_id,
        )

    def recorded(self, original: int) -> dict[str, Any]:
        path = self.recordings / f"t07b-records-p{original:04d}.json"
        if not path.is_file():
            return {}
        found: dict[str, Any] = json.loads(path.read_text())["response"]["responses"][0]["output"]
        return found

    def as_recorded(self, number: int) -> dict[str, Any]:
        """The old pipeline's own answer, unchanged: the recordings were made in its shape."""
        original = self.numbers[number - 1]
        lists = ("printed_dates", "facts", "references_out", "availability_evidence",
                 "actions_requested_of_clinician", "entries")  # fmt: skip
        return {"source_type": self.keys[original], **{k: [] for k in lists}, **self.recorded(original),
                "page_no": number}  # fmt: skip

    def page(self, number: int, block: str) -> dict[str, Any]:
        order: list[str] = []
        words: dict[str, str] = {}
        anchor_of: dict[str, str] = {}
        anchor = first = ""
        for line in block.splitlines():
            word_id, _, shown = line.removeprefix("> ").partition(" ")
            if not _WORD.match(word_id):
                continue
            if line.startswith("> "):
                anchor, first = word_id, first or word_id
            anchor_of[word_id] = anchor
            if shown:
                order.append(word_id)
                words[word_id] = shown
        original = self.numbers[number - 1]
        recorded = self.recorded(original)

        said_by = {w: atoms(t) for w, t in words.items()}  # once a word: a dense page has thousands

        def runs(among: Sequence[str], value: str) -> list[str] | None:
            said = atoms(value)
            if not said:
                return None
            for i in range(len(among)):
                found: list[str] = []
                for j in range(i, len(among)):
                    found += said_by[among[j]]
                    if len(found) >= len(said) or found != said[: len(found)]:
                        break
                if found == said:
                    return list(among[i : j + 1])
            return None

        facts: list[dict[str, Any]] = []
        taken: set[str] = set()
        printed = dates.find([(w, words[w]) for w in order], self.pack)
        for fact in recorded.get("facts") or []:
            cited = [w for w in fact.get("word_ids") or [] if w in words]  # word ids are the page's own
            fields: list[dict[str, Any]] = []
            for name, value in (fact.get("fields") or {}).items():
                if isinstance(value, bool):
                    if said := [w for w in cited if words[w].casefold() == name]:
                        fields.append({"name": name, "word_ids": said, "yes": value})
                elif ids := runs(cited, str(value or "")):
                    fields.append({"name": name, "word_ids": ids})
            made_of = runs(cited, str(fact.get("value") or "")) or cited
            if taken.intersection(made_of):  # two rows printing the same value are pointed at a row each
                elsewhere = runs([w for w in order if w not in taken], str(fact.get("value") or ""))
                if elsewhere:
                    made_of = elsewhere
                    fields = [f for f in fields if not taken.intersection(f["word_ids"])]
            taken.update(made_of)
            parts, name_words = self.split(fact, made_of, words, order)
            if parts:
                fields = [f for f in fields if f["name"] not in {p["name"] for p in parts}] + parts
            used = {f["name"] for f in fields}
            for name in self.mandatory.get(fact["kind"], []):
                if name in used:
                    continue
                if f"{fact['kind']}.{name}" in self.dated:
                    given = str((fact.get("fields") or {}).get(name) or fact.get("event_date") or "")
                    ids = _date_words(printed, order, made_of, given)
                else:
                    spare = [w for w in made_of if w not in {w for f in fields for w in f["word_ids"]}]
                    ids = name_words or spare or made_of
                    if not any(c.isalpha() for w in ids for c in words[w]):  # figures alone name nothing
                        ids = runs(order, str((fact.get("fields") or {}).get(name) or "")) or ids
                if ids:
                    fields.append({"name": name, "word_ids": ids})
                    used.add(name)
            rest = next((n for n in self.text_fields.get(fact["kind"], []) if n not in used), None)
            if rest and not parts and set(made_of) - {w for f in fields for w in f["word_ids"]}:
                fields.append({"name": rest, "word_ids": made_of})
            anchored = next((w for f in fields for w in f["word_ids"]), cited[0] if cited else None)
            if anchored is not None:
                facts.append(
                    {"kind": fact["kind"], "clinician_role": None, "entry_anchor": first,
                     "record_anchor": anchor_of[anchored], "fields": fields}
                )  # fmt: skip
        listed = ("references_out", "availability_evidence", "actions_requested_of_clinician")
        kinds = [e["kind"] for e in recorded.get("entries") or []] + [f["kind"] for f in facts]
        entry = {"kind": (kinds or [self.pack.fact_kinds()[0]["key"]])[0], "author_role": None, "specialty": None}
        entries = [{**entry, "first_word_id": order[0], "last_word_id": order[-1]}] if order else []
        return {"page_no": number, "source_type": self.keys[original], "facts": facts, "entries": entries,
                **{name: recorded.get(name) or [] for name in listed}}  # fmt: skip

    def split(
        self, fact: Mapping[str, Any], made_of: list[str], words: Mapping[str, str], order: Sequence[str]
    ) -> tuple[list[dict[str, Any]], list[str] | None]:
        """A recorded value as the schema asks for it: figure and unit, or name and strength, each in its field.
        Returns the fields, and the words of the name printed before a figure (its nearest printing above it)."""
        own = self.fields_of.get(fact["kind"], ())
        figured = [n for n, w in enumerate(made_of) if any(c.isdigit() for c in words[w])]
        if not figured or len(made_of) < 2:
            return [], None
        if {"value", "unit"} <= set(own) and figured[0] == 0:
            name = next(iter(self.mandatory.get(fact["kind"], [])), "")
            wanted = atoms(str((fact.get("fields") or {}).get(name) or ""))
            above = order[: order.index(made_of[0])]
            found = [
                list(above[i:j])
                for i in range(len(above))
                for j in range(i + 1, min(i + 8, len(above)) + 1)
                if wanted and [a for w in above[i:j] for a in atoms(words[w])] == wanted
            ]
            parts = [{"name": "value", "word_ids": made_of[:1]}, {"name": "unit", "word_ids": made_of[1:]}]
            return parts, found[-1] if found else None
        if "dose" in own and figured[0] > 0:
            first, at = self.mandatory[fact["kind"]][0], figured[0]
            if (fact.get("fields") or {}).get("dose"):  # the instructions are the dose: the name keeps the strength
                return [{"name": first, "word_ids": made_of[: at + 1]}], None
            return [{"name": first, "word_ids": made_of[:at]}, {"name": "dose", "word_ids": [made_of[at]]}], None
        return [], None


def _date_words(found: Sequence[Any], order: Sequence[str], record: Sequence[str], given: str) -> list[str]:
    """The printed date a fact is read with: the recorded one, else the nearest at or above its words."""
    place = {w: n for n, w in enumerate(order)}
    at = max((place[w] for w in record if w in place), default=len(order))
    same = [d for d in found if d.value.isoformat() == given]
    above = [d for d in same or found if place[d.word_ids[0]] <= at]
    best = above[-1] if above else next(iter(same), None)
    return list(best.word_ids) if best else []


# --- the run -----------------------------------------------------------------------------------------


@contextlib.contextmanager
def _environment(env: Mapping[str, str], page_numbers: Callable[[str], str]) -> Iterator[None]:
    """The run's settings in `os.environ`, nothing of the app's own database or services, and a blind sample drawn
    by page number so a replay samples the same pages. Extraction waits until every page is read, so which pages go
    together, and which a run stopped early has read, never depend on timing. All put back afterwards."""
    before = dict(os.environ)
    sampler, waiting = lanes.HashSampler, repo.pages_to_extract
    case_pages, extract_as_ready = progressive._pages, progressive._extract_as_ready

    async def shuffled(*args: Any, **kwargs: Any) -> Any:
        return send_order(await waiting(*args, **kwargs))

    async def shuffled_pages(ctx: Any) -> list[Any]:
        return send_order(await case_pages(ctx))

    async def extract_once_read(
        ctx: Any, services: Any, splitting: asyncio.Task[None], reading: asyncio.Task[None]
    ) -> bool:
        await asyncio.wait({splitting, reading})
        return await extract_as_ready(ctx, services, splitting, reading)

    repo.pages_to_extract = shuffled
    progressive._pages, progressive._extract_as_ready = shuffled_pages, extract_once_read
    for name in [n for n in os.environ if n.startswith(("DATABASE_URL", "SUPABASE_", "RESEND_", "SENTRY_"))]:
        del os.environ[name]
    os.environ.update(env)
    os.environ["KEY_PROVIDER"] = "local"  # the run seals with a throwaway key
    lanes.HashSampler = lambda case, page, version: sampler("eval", page_numbers(page), version)  # type: ignore[assignment,misc]
    try:
        yield
    finally:
        lanes.HashSampler = sampler  # type: ignore[misc]
        repo.pages_to_extract = waiting
        progressive._pages, progressive._extract_as_ready = case_pages, extract_as_ready
        os.environ.clear()
        os.environ.update(before)


async def _stored(h: Any, numbers: Sequence[int]) -> dict[str, Any]:
    """What the job stored, by the bundle's own page numbers."""
    from psycopg.rows import dict_row

    from tests.repository.test_pipeline_support import facts_of, page_words

    cursor = h.admin.cursor(row_factory=dict_row)
    rows = cursor.execute(
        "select p.bundle_page_no, r.*, r.reasons::text[] as reasons, r.reason_groups::text[] as reason_groups,"
        " r.action::text as action from app.page_stage_results r join app.pages p on p.id = r.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " order by p.bundle_page_no, r.stage_version",
        (h.case_id,),
    ).fetchall()
    by_page: dict[int, list[Mapping[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        by_page[int(row["bundle_page_no"])].append(row)
    reports = [
        {**report, "page": numbers[n - 1]}
        for n, own in sorted(by_page.items())
        for report in lane_report.from_rows(own)
    ]
    failed = {r["page"] for r in reports if r["failed"]}
    pages: dict[str, Any] = {}
    regions: list[str] = []
    number_of = {page["id"]: numbers[int(page["bundle_page_no"]) - 1] for page in h.pages()}
    for page in h.pages():
        number = numbers[int(page["bundle_page_no"]) - 1]
        analysis = cursor.execute(
            "select reason, needs_human, extracted_at from app.page_analysis where page_id = %s", (page["id"],)
        ).fetchone()
        confidence = dict(
            h.admin.execute("select word_id, confidence from app.ocr_words where page_id = %s", (page["id"],))
        )
        words = await page_words(h, page["id"])
        pages[str(number)] = {
            "words": [
                {"id": w, "text": t, "struck": s, "conf": float(confidence.get(w) or 1.0)}
                for w, (t, s) in words.items()
            ],
            "source_type": page["source_type"],
            "reason": analysis["reason"] if analysis else None,
            "failed": number in failed or analysis is None or analysis["extracted_at"] is None,
            "unreadable": bool(page["unreadable"]),
            "handwriting": bool(page["handwriting"]),
            "copy": page["duplicate_of_page_id"] is not None,
            "copy_of": number_of.get(page["duplicate_of_page_id"]),
        }
        regions += [
            r["reason"]
            for r in cursor.execute(
                "select reason from app.page_regions where page_id = %s and superseded_at is null", (page["id"],)
            ).fetchall()
        ]
    facts = []
    for fact in facts_of(h):
        model = str(fact.get("model_id") or "")
        facts.append(
            {
                "page": numbers[int(fact["bundle_page_no"]) - 1],
                "kind": fact["kind"],
                "value": fact["value"],
                "fields": fact["fields"],
                "word_ids": list(fact["word_ids"]),
                "lane": next((lane for lane in lanes_report.LANES if f"-{lane}-" in model), None),
                "answer_ids": [str(a) for a in fact.get("answer_ids") or []],
                "event_date": fact["event_date"].isoformat() if fact["event_date"] else None,
                "date_basis": fact["date_basis"],
            }
        )
    for report in reports:
        for lane in report["lanes"]:
            lane["flagged"] = list(lane["flagged"] or [])
            lane["sweep_answer_ids"] = [str(i) for i in lane["sweep_answer_ids"] or []]
    return {"pages": pages, "facts": facts, "reports": reports, "regions": regions}


def _finished(reports: Sequence[Mapping[str, Any]]) -> set[int]:
    """The pages a stopped run read to the end: not one still waiting for the second lane."""
    return {
        r["page"]
        for r in reports
        if not (r["lanes"] and r["lanes"][-1]["action"] == "escalate" and r["lanes"][-1]["lane"] == 1)
    }


def _read_to_the_end(state: Mapping[str, Any], asked: set[int], pipeline: str) -> set[int]:
    """The pages a stopped run finished. The old pipeline leaves no lane reports: a page it asked about and stored."""
    if pipeline == "old":
        return {n for n in asked if not state["pages"][str(n)]["failed"]}
    return _finished(state["reports"])


def _check_same(saved: Path, pipeline: str, numbers: Sequence[int]) -> None:
    """A saved run can answer only for its own pipeline and pages. One saved before either was noted was the new
    pipeline's."""
    before = next(read_lines(saved), {})
    pages = before.get("page_numbers")
    same_pages = pages == list(numbers) if pages is not None else before.get("pages") == len(numbers)
    if before.get("pipeline", "v4") != pipeline or not same_pages:
        raise ValueError("a saved run is used only with the same pipeline and the same pages")


def _truth(numbers: Sequence[int]) -> dict[str, Any]:
    wanted = set(numbers)
    pack = default_library().combine(*CODES)

    def read_date(text: str) -> str | None:
        found = dates.find([(f"w{n}", word) for n, word in enumerate(text.split(), start=1)], pack)
        return found[0].value.isoformat() if len(found) == 1 else None

    return {
        "facts": [f for f in _expected("facts.json") if f["page"] in wanted],
        "read_date": read_date,
        "pages": [{"page": p["page"], "source_key": p["source_type"]} for p in _expected("sources.json")],
        "action_kinds": list(pack.extraction_rules().action_kinds),
        "rules": miss_profile.rules_from_pack(pack),
    }


async def execute(
    *,
    scratch: Scratch,
    out: Path,
    paid: bool,
    env: Mapping[str, str],
    limit_pounds: float,
    pages: Sequence[int] | None = None,
    pipeline: str = "v4",
    replay: Path | None = None,
    resume: Path | None = None,
    check: Callable[[str], None] = check_scratch_dsn,
    api_key: str = "",
) -> dict[str, Any]:
    """The whole run; returns the report it saved as the file's last line."""
    import psycopg

    from app.core.ai.recordings import FixtureStore
    from app.core.db import Database
    from app.core.email import OutboxMailer
    from app.features.pipeline import wiring
    from tests.repository.test_pipeline_support import harness, identifier_leaked, rekeyed_store
    from tests.support.files import local_storage
    from tests.support.packs import LAUNCH
    from tests.support.seed import Seed

    for dsn in (scratch.admin_dsn, scratch.api_dsn, scratch.worker_dsn):
        check(dsn)
    mode = "replay" if replay else ("paid" if paid else "recorded")
    limit = limit_pounds * USD_PER_GBP
    source: Source | None = None
    if pages is None:
        source = _bundle_source()
        numbers = sorted(source.pages)
    else:
        numbers = list(pages)
    if earlier := replay or resume:
        _check_same(earlier, pipeline, numbers)
    carried = 0.0
    if resume is not None:
        before = next(read_lines(resume), {})
        if before.get("mode") != mode or not ledger_path(resume).is_file():
            raise ValueError("--resume takes a saved run of the same kind, with its .spend file beside it")
        check_carried(resume)
        check_not_resumed(resume)
        carried = spent_usd(resume)
    source = source or _bundle_source()  # large: when pages are named, loaded after the saved-file checks
    cell = run_env(env, limit_usd=limit, pages=len(numbers), pipeline=pipeline)
    settings = ai_settings(cell)
    originals = [source.pages[n] for n in numbers]
    whole = numbers == sorted(source.pages)
    document = (BUNDLE / "records.pdf").read_bytes() if whole else _merged(originals)
    inner: BedrockClient
    if replay is not None:
        inner = ReplayClient(replay)
    elif paid:
        inner = LiveAnthropic(settings, api_key)
    else:
        inner = CommittedClient(source, numbers)
    meter = Meter(math.inf if replay is not None else limit, spent=carried)  # a replay costs nothing
    saver = Saver(out)
    ledger = None if replay is not None else Ledger(out, carried)
    header = {
        "type": "header", "mode": mode, "pipeline": pipeline, "pages": len(numbers), "page_numbers": numbers,
        "limit_pounds": limit_pounds, "usd_per_gbp": USD_PER_GBP, "priced_on": PRICED_ON, "prices_usd": PRICES,
        "thresholds": {k: v for k, v in cell.items() if _THRESHOLDS.match(k)},
        **({"carried_from": resume.name} if resume else {}),
    }  # fmt: skip
    saved = Saved(resume, resume=True) if resume else None
    client = MeteredClient(inner, meter, saver, ledger, resume=saved, header=header, plain_resend=pipeline == "old")
    if replay is not None:
        for charge in replay_charges(replay):
            client.carry_charge(charge)
    try:
        if resume is not None:
            mark_resumed(resume, out)
        api_db = Database(scratch.api_dsn, max_size=10)
        await api_db.open()
        storage = await local_storage(scratch.auth_env)
        try:
            with (
                tempfile.TemporaryDirectory() as folder,
                psycopg.connect(scratch.admin_dsn, autocommit=True) as admin,
            ):
                if whole:
                    store = FixtureStore(source.recordings)
                else:
                    store = rekeyed_store(Path(folder) / "recordings", document, originals, source.recordings)
                known: dict[str, str] = {}

                def page_number(page_id: str) -> str:
                    if page_id not in known:
                        row = admin.execute("select bundle_page_no from app.pages where id = %s", (page_id,)).fetchone()
                        known[page_id] = str(row[0]) if row else page_id
                    return known[page_id]

                seed = Seed(admin)
                expert = seed.person()
                case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
                case = source.case
                with _environment(cell, page_number):
                    started = time.monotonic()
                    async with harness(
                        admin=admin,
                        api_db=api_db,
                        worker_dsn=scratch.worker_dsn,
                        auth_env=scratch.auth_env,
                        client_for=None,
                        storage=storage,
                        expert=expert,
                        case_id=case_id,
                        ocr_store=store,
                        pool_max=20,
                        names=case["case_names"],
                        dates_of_birth=[dt.date.fromisoformat(case["dob"])],
                    ) as h:
                        services = wiring.current()
                        services.kit = AiKit(settings, None, direct=client, direct_retries=8)
                        services.mailer = OutboxMailer()  # nothing leaves the machine
                        await h.upload(document)
                        statuses = await h.drain(timeout=4 * 3600)
                        seconds = time.monotonic() - started
                        state = await _stored(h, numbers)
        finally:
            await storage.aclose()
            await api_db.close()
        recognise = default_library().combine(*CODES).identifier_recognisers()
        state.update(
            recorded=not paid,
            seconds=None if resume or replay else round(seconds, 1),
            texts_sent=len(client.texts),
            leaked=sum(identifier_leaked([t], source.case, recognise) for t in client.texts),
        )
        unfinished = sorted(set(statuses.values()) - {"done"})
        stopped = meter.stopped or (f"job_{unfinished[0]}" if unfinished else None)
        skipped: set[int] = set()
        waiting: set[int] = set()
        if isinstance(inner, ReplayClient):
            for charge in inner.saved.unused_charges():
                client.carry_charge(charge)
            skipped = {numbers[n - 1] for n in inner.never_asked()}
            waiting = {numbers[n - 1] for n in inner.not_finished()}
        sent = [n for c in client.records for n, _ in c["pages"]] + [n for c in client.failed for n in c["pages"]]
        asked = {numbers[n - 1] for n in sent}
        state["asked"] = sorted(asked)
        if stopped or skipped or waiting:  # only what was read to the end is scored
            finished = _read_to_the_end(state, asked, pipeline)
            begun = asked if pipeline == "old" else {r["page"] for r in state["reports"]}
            waiting = (waiting | (begun - finished)) - skipped
            state["read"] = sorted(finished - skipped - waiting)
            state["not_finished"] = sorted(waiting)
        saver.write({"type": "state", **state})
        unanswered = getattr(inner, "unanswered", 0)
        stopped = stopped or ("unanswered_in_replay" if unanswered else None)
        report = {
            "type": "report",
            "partial": stopped is not None,
            "stopped": stopped,
            "spent_pounds": meter.spent / USD_PER_GBP if replay is None else 0.0,
            "unanswered": unanswered,
            "pages_never_asked": len(skipped),
            "pages_not_finished": len(waiting),
            "refused": client.refused,
            "not_sent": dict(client.not_sent),
            "figures": lanes_report.figures(state, client.records, _truth(numbers), failed=client.failed),
        }
        saver.write(report)
        return report
    except BaseException as problem:
        spent = meter.spent / USD_PER_GBP
        saver.write({"type": "report", "partial": True, "failed": type(problem).__name__, "spent_pounds": spent})
        raise
    finally:
        saver.close()


def command(args: argparse.Namespace, env: Mapping[str, str] | None) -> int:
    source_env = dict(os.environ if env is None else env)

    def refuse(why: str) -> int:
        print(f"lanes-live cannot run: {why}", file=sys.stderr)
        return NEEDS_CLOUD

    if args.confirm_paid == args.recorded:
        return refuse("give exactly one of --confirm-paid (costs money) and --recorded")
    missing = [
        flag
        for flag, value in (("--max-pounds", args.max_pounds), ("--out", args.out), ("--scratch-dir", args.scratch_dir))
        if value is None
    ]
    if missing:
        return refuse(f"it needs {' '.join(missing)}")
    provider = source_env.get("AI_PRIMARY_PROVIDER", "").strip().lower()
    if provider != "anthropic" and (provider or args.confirm_paid):
        return refuse("it sends to the direct API only: AI_PRIMARY_PROVIDER=anthropic")
    key = source_env.get("ANTHROPIC_API_KEY", "").strip()
    if args.confirm_paid and (not key or args.replay):
        return refuse("a paid run needs ANTHROPIC_API_KEY and takes no --replay")
    if args.resume and args.replay:
        return refuse("--resume pays for what is missing and --replay pays for nothing: give one")
    if not args.max_pounds > 0:
        return refuse("--max-pounds must be more than 0")
    try:
        _check_out(args.out)
        _check_out(ledger_path(args.out))
        if args.replay and not args.replay.is_file():
            raise ValueError("the --replay file is not there")
        if args.resume and not (args.resume.is_file() and ledger_path(args.resume).is_file()):
            raise ValueError("the --resume file, or its .spend file, is not there")
        if args.resume:
            check_carried(args.resume)
            check_not_resumed(args.resume)
        pages = None if args.sample_pages is None else live_sample.select(EVAL / "expected", args.sample_pages).pages
        scratch = _scratch_from(args.scratch_dir)
    except (ConfigError, ValueError) as problem:
        return refuse(str(problem))
    try:
        report = asyncio.run(
            execute(
                scratch=scratch,
                out=args.out,
                paid=args.confirm_paid,
                env=source_env,
                limit_pounds=args.max_pounds,
                pages=pages,
                pipeline=args.pipeline,
                replay=args.replay,
                resume=args.resume,
                api_key=key if args.confirm_paid else "",
            )
        )
    except (Exception, KeyboardInterrupt) as problem:
        if not args.out.exists():  # nothing was started, so nothing was sent
            if isinstance(problem, ConfigError | ValueError):
                return refuse(str(problem))
            raise
        spent = spent_usd(args.out) / USD_PER_GBP if ledger_path(args.out).is_file() else 0.0
        print(
            f"lanes-live stopped: {type(problem).__name__}; spent_pounds={spent:.2f};"
            f" what was paid for is saved in {args.out} (carry on with --resume)",
            file=sys.stderr,
        )
        return 1
    why = None
    if report["partial"]:
        why = str(report["stopped"])
        if report["unanswered"]:
            why += f", {report['unanswered']} requests had no saved answer"
        if report["pages_never_asked"]:
            why += f", {report['pages_never_asked']} pages never asked and not scored"
        if report["pages_not_finished"]:
            why += f", {report['pages_not_finished']} pages not finished and not scored"
    print(lanes_report.render(report["figures"], partial=why))
    print(
        f"partial={report['partial']} stopped={report['stopped']} spent_pounds={report['spent_pounds']:.2f}"
        f" unanswered={report['unanswered']} pages_never_asked={report['pages_never_asked']}"
        f" pages_not_finished={report['pages_not_finished']}"
        f" refused={report['refused']} not_sent={report['not_sent']}"
    )
    if not args.confirm_paid:
        print("Recorded answers say nothing about a live model's accuracy.")
    return 1 if report["partial"] else 0
