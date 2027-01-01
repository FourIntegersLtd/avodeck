"""The one paid run (work package P1h): the real `process_bundle` job over the synthetic corpus, lanes, sweep and
progressive readiness on, OCR recorded, on the scratch database, against the direct Anthropic API (synthetic data
only, ADR 0036), under a money limit.

    python -m app.evals.run --task lanes-live --max-pounds 20 --out FILE --scratch-dir DIR --confirm-paid

`--recorded` instead of `--confirm-paid` answers from the committed recordings (or `--replay FILE`, from a saved
run) and never builds a client that can reach the network. Recorded answers are written from the expected facts:
they say nothing about a live model's accuracy.

Spend bounds: only T-07b and T-07s are ever sent; before each request the money spent, plus the most this one and
every open one could cost, must fit the limit; the first request for each model goes alone.

FILE is one JSON object a line: a header, each answer as it arrives (requests as hashes), what the job stored, and
the figures. A crash or a stop keeps every answer already paid for. Only counts are printed (rule 6).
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
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import asdict, dataclass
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
from app.core.config import ANTHROPIC_ENDPOINT, ConfigError, ai_settings
from app.core.errors import ProcessingPaused
from app.core.packs import default_library
from app.evals import lanes_report, miss_profile
from app.evals.extraction_live import (
    BUNDLE,
    CODES,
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
from app.features.pipeline import dates, lane_report, lanes

TASKS = ("T-07b", "T-07s")
PRICED_ON = "2026-12-10"  # Anthropic's first-party list prices, US dollars per million tokens (prompts up to 100k)
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-4-6": (3.00, 15.00)}
CACHE_WRITE, CACHE_READ = 1.25, 0.10  # times the input price
USD_PER_GBP = 1.25  # assumed, not looked up: set low, so the pounds limit stops early rather than late
LANE_OF = {"claude-haiku-5-5": "lane1", "claude-sonnet-4-6": "lane2"}
_OVERHEAD = 2000  # tokens the API adds for the tool and framing, generously
_LANE_NUMBERS = {
    "INPUT_TPM": 10_000_000, "RPM": 1000, "CONCURRENCY": 50, "BURST": 50, "MAX_TOKENS_BATCH": 16000,
    "MAX_TOKENS_SWEEP": 8000, "MAX_TOKENS_RETRY": 32000, "MAX_RESERVATION": 1_000_000, "MAX_IN_FLIGHT": 5_000_000,
}  # fmt: skip
# What the caller's environment may tune; everything else the run uses is fixed here.
_THRESHOLDS = re.compile(r"^(LANE_[A-Z_]+|SWEEP_BATCH_REGIONS|AI_EXTRACTION_BATCH_SIZE|AI_ENTRY_COVERAGE_FLOOR)$")


def run_env(caller: Mapping[str, str]) -> dict[str, str]:
    """The cell this run pretends to be. Its Bedrock and Azure names are placeholders that are never contacted."""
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
        "AI_COST_GUARD_MULTIPLE": "10",  # the money limit is this run's guard, not the case's token allowance
    }
    for lane, name in ((1, "haiku"), (2, "sonnet")):
        env[f"BEDROCK_LANE{lane}_MODEL_ID"] = f"anthropic.claude-{name}-lane{lane}-eval-v1:0"
        env.update({f"BEDROCK_LANE{lane}_{k}": str(v) for k, v in _LANE_NUMBERS.items()})
    env.update({k: v for k, v in caller.items() if _THRESHOLDS.match(k)})
    env.update(PIPELINE_LANES="1", PIPELINE_PROGRESSIVE_READY="1", AI_PRIMARY_PROVIDER="anthropic")
    env["ANTHROPIC_API_KEY"] = "not-a-key"  # the settings ask for one; a paid client is given the real one directly
    return env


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
    def __init__(self, limit_usd: float) -> None:
        self.limit = limit_usd
        self.spent = self.reserved = self.peak = 0.0
        self.calls = 0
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


def request_id(request: ModelRequest) -> str:
    parts = (
        request.model_id, str(request.task_id), _sha(request.system),
        _sha(json.dumps(dict(request.context), sort_keys=True, default=str)), _sha(request.text),
        _sha(json.dumps(dict(request.schema), sort_keys=True, default=str)), str(request.max_tokens),
    )  # fmt: skip
    return _sha("\x1f".join(parts))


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
    every answer saved as it arrives."""

    def __init__(self, inner: BedrockClient, meter: Meter, saver: Saver) -> None:
        self.inner, self.meter, self.saver = inner, meter, saver
        self.endpoint = inner.endpoint
        self.records: list[dict[str, Any]] = []
        self.texts: list[str] = []
        self.not_sent: collections.Counter[str] = collections.Counter()
        self.refused = 0
        self._running = 0
        self._proven: set[str] = set()
        self._first: dict[str, asyncio.Lock] = collections.defaultdict(asyncio.Lock)
        if isinstance(inner, LiveAnthropic):
            self._watch(inner)

    def _watch(self, client: LiveAnthropic) -> None:
        messages = client.client.messages
        send = messages.stream

        def stream(**params: Any) -> Any:
            call = _CALL.get()
            if call is not None:
                call.requests += 1
                if call.requests > 1 and call.first:  # the client's own resend: the strict schema was refused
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
        if request.model_id not in self._proven:
            async with self._first[request.model_id]:
                if request.model_id not in self._proven:
                    return await self._one(request, first=True)
        return await self._one(request, first=False)

    async def _halt(self) -> ModelResponse:
        while self._running:  # pausing the job cancels its other calls: let the paid ones finish and be saved
            await asyncio.sleep(0.01)
        raise ProcessingPaused("model_unavailable")

    async def _one(self, request: ModelRequest, *, first: bool) -> ModelResponse:
        worst = worst_cost_usd(request)
        if not await self.meter.reserve(worst):
            return await self._halt()
        call = _Call(first=first)
        token = _CALL.set(call)
        started = time.monotonic()
        self._running += 1
        self.texts.append(request.text)
        charged, halt = 0.0, False
        head = {"key": request_id(request), "task": request.task_id, "model": request.model_id}
        try:
            try:
                answer = await self.inner.invoke(request)
            except ProcessingPaused:
                halt = True
            except (ModelRequestRefused, ModelUnavailable) as failure:
                usage = call.usage or Usage()
                charged = cost_usd(request.model_id, usage)
                self.saver.write({"type": "failed", **head, "failure": type(failure).__name__, "usage": asdict(usage)})
                if first:
                    self.meter.stopped, halt = "first_call_refused", True
                elif isinstance(failure, ModelUnavailable):
                    raise
                else:  # one page the model would not answer fails alone, not the run
                    self.refused += 1
                    return ModelResponse(
                        output={}, input_tokens=usage.input, output_tokens=usage.output, model_id=request.model_id
                    )
            except BaseException as failure:
                # With no status from the API the request may have run and been billed: count its worst.
                unknown = getattr(failure, "status", None) is None
                charged = cost_usd(request.model_id, call.usage) if call.usage else (worst if unknown else 0.0)
                self.saver.write({"type": "failed", **head, "failure": type(failure).__name__, "charged_usd": charged})
                raise
            else:
                usage = call.usage or Usage(answer.input_tokens, answer.output_tokens)
                seconds = call.seconds if call.seconds is not None else time.monotonic() - started
                charged = cost_usd(request.model_id, usage)
                self._proven.add(request.model_id)
                self.meter.calls += 1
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
            await self.meter.settle(worst, charged)
        assert halt
        return await self._halt()


# --- answers without the network ---------------------------------------------------------------------


class ReplayClient:
    """A saved run's answers, by the hash of each request; the nth ask gets the nth, later ones the last."""

    endpoint = ANTHROPIC_ENDPOINT

    def __init__(self, path: Path) -> None:
        self.answers: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for record in read_lines(path):
            if record.get("type") == "answer":
                self.answers[record["key"]].append(record)
        self.asked: collections.Counter[str] = collections.Counter()
        self.unanswered = 0

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        key = request_id(request)
        saved = self.answers.get(key)
        if not saved:  # a changed threshold asks something the run never paid for
            self.unanswered += 1
            return ModelResponse(output={}, input_tokens=0, output_tokens=0, model_id=request.model_id)
        record = saved[min(self.asked[key], len(saved) - 1)]
        self.asked[key] += 1
        usage = Usage(**record["usage"])
        if call := _CALL.get():
            call.usage, call.seconds = usage, record["seconds"]
        return ModelResponse(
            output=record["output"],
            input_tokens=usage.input,
            output_tokens=usage.output,
            model_id=request.model_id,
        )


_PAGE = re.compile(r"^=== PAGE (\d+) ===$", re.MULTILINE)
_WORD = re.compile(r"^p\d+w\d+$")


class CommittedClient:
    """The recorded one-call answers, given as a lane gives them: each field pointed at the words that print it. No
    recording answers the sweep's question, so it finds nothing."""

    endpoint = ANTHROPIC_ENDPOINT

    def __init__(self, source: Source, numbers: Sequence[int]) -> None:
        self.numbers = list(numbers)  # this run's page n is the bundle's page numbers[n - 1]
        self.keys = {int(p["page"]): p["source_type"] for p in _expected("sources.json")}
        self.recordings = source.recordings / "answer"
        pack = default_library().combine(*CODES)
        shaped = pack.extraction_rules().span_shapes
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
            output = {"pages": [self.page(int(parts[i]), parts[i + 1]) for i in range(1, len(parts), 2)]}
        tokens = math.ceil(len(json.dumps(output)) / 4)
        return ModelResponse(
            output=output,
            input_tokens=math.ceil(len(request.text) / 4),
            output_tokens=tokens,
            model_id=request.model_id,
        )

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
        path = self.recordings / f"t07b-records-p{original:04d}.json"
        recorded = json.loads(path.read_text())["response"]["responses"][0]["output"] if path.is_file() else {}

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
            used = {f["name"] for f in fields}
            rest = next((n for n in self.text_fields.get(fact["kind"], []) if n not in used), None)
            if rest and set(made_of) - {w for f in fields for w in f["word_ids"]}:
                fields.append({"name": rest, "word_ids": made_of})
            anchored = next((w for f in fields for w in f["word_ids"]), cited[0] if cited else None)
            if anchored is not None:
                facts.append(
                    {"kind": fact["kind"], "clinician_role": None, "entry_anchor": first,
                     "record_anchor": anchor_of[anchored], "fields": fields}
                )  # fmt: skip
        listed = ("references_out", "availability_evidence", "actions_requested_of_clinician", "entries")
        return {"page_no": number, "source_type": self.keys[original], "facts": facts,
                **{name: recorded.get(name) or [] for name in listed}}  # fmt: skip


# --- the run -----------------------------------------------------------------------------------------


@contextlib.contextmanager
def _environment(env: Mapping[str, str], page_numbers: Callable[[str], str]) -> Iterator[None]:
    """The run's settings in `os.environ`, nothing of the app's own database or services, and a blind sample drawn
    by page number so a replay samples the same pages. All put back afterwards."""
    before = dict(os.environ)
    sampler = lanes.HashSampler
    for name in [n for n in os.environ if n.startswith(("DATABASE_URL", "SUPABASE_", "RESEND_", "SENTRY_"))]:
        del os.environ[name]
    os.environ.update(env)
    os.environ["KEY_PROVIDER"] = "local"  # the run seals with a throwaway key
    lanes.HashSampler = lambda case, page, version: sampler("eval", page_numbers(page), version)  # type: ignore[assignment,misc]
    try:
        yield
    finally:
        lanes.HashSampler = sampler  # type: ignore[misc]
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
        }
        regions += [
            r["reason"]
            for r in cursor.execute(
                "select reason from app.page_regions where page_id = %s and superseded_at is null", (page["id"],)
            ).fetchall()
        ]
    facts = []
    lane_of = {f"lane{n}": f"lane{n}" for n in (1, 2)}
    for fact in facts_of(h):
        model = str(fact.get("model_id") or "")
        facts.append(
            {
                "page": numbers[int(fact["bundle_page_no"]) - 1],
                "kind": fact["kind"],
                "value": fact["value"],
                "fields": fact["fields"],
                "word_ids": list(fact["word_ids"]),
                "lane": next((lane for lane in lane_of if f"-{lane}-" in model), None),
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
    replay: Path | None = None,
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
    cell = run_env(env)
    settings = ai_settings(cell)
    source = _bundle_source()
    numbers = list(pages) if pages is not None else sorted(source.pages)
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
    limit = math.inf if replay is not None else limit_pounds * USD_PER_GBP  # a replay costs nothing
    meter = Meter(limit)
    saver = Saver(out)
    client = MeteredClient(inner, meter, saver)
    saver.write(
        {"type": "header", "mode": "replay" if replay else ("paid" if paid else "recorded"), "pages": len(numbers),
         "limit_pounds": limit_pounds, "usd_per_gbp": USD_PER_GBP, "priced_on": PRICED_ON, "prices_usd": PRICES,
         "thresholds": {k: v for k, v in cell.items() if _THRESHOLDS.match(k)}}
    )  # fmt: skip
    try:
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
            seconds=round(seconds, 1),
            texts_sent=len(client.texts),
            leaked=sum(identifier_leaked([t], source.case, recognise) for t in client.texts),
        )
        saver.write({"type": "state", **state})
        unfinished = sorted(set(statuses.values()) - {"done"})
        stopped = meter.stopped or (f"job_{unfinished[0]}" if unfinished else None)
        report = {
            "type": "report",
            "partial": stopped is not None,
            "stopped": stopped,
            "spent_pounds": meter.spent / USD_PER_GBP if replay is None else 0.0,
            "unanswered": getattr(inner, "unanswered", 0),
            "refused": client.refused,
            "not_sent": dict(client.not_sent),
            "figures": lanes_report.figures(state, client.records, _truth(numbers)),
        }
        saver.write(report)
        return report
    except BaseException as problem:
        saver.write({"type": "report", "partial": True, "failed": type(problem).__name__})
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
    if not args.max_pounds > 0:
        return refuse("--max-pounds must be more than 0")
    try:
        _check_out(args.out)
        if args.replay and not args.replay.is_file():
            raise ValueError("the --replay file is not there")
        scratch = _scratch_from(args.scratch_dir)
        report = asyncio.run(
            execute(
                scratch=scratch,
                out=args.out,
                paid=args.confirm_paid,
                env=source_env,
                limit_pounds=args.max_pounds,
                replay=args.replay,
                api_key=key if args.confirm_paid else "",
            )
        )
    except (ConfigError, ValueError) as problem:
        return refuse(str(problem))
    print(lanes_report.render(report["figures"]))
    print(
        f"partial={report['partial']} stopped={report['stopped']} spent_pounds={report['spent_pounds']:.2f}"
        f" unanswered={report['unanswered']} refused={report['refused']} not_sent={report['not_sent']}"
    )
    if not args.confirm_paid:
        print("Recorded answers say nothing about a live model's accuracy.")
    return 1 if report["partial"] else 0
