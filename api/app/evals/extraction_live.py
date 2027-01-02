"""The paid, bounded live check of T-07b: the real `process_bundle` job over a fixed sample of synthetic
pages, with recorded OCR and the live model, on the scratch database, files in an in-process S3
stand-in and email kept in memory.

Spend bounds: only T-07b is ever sent (other tasks are answered empty, here), no request past
`--max-calls` (the client's own resend of a schema refused as strict counts as one more), nothing at
all without `--confirm-paid`. The result holds counts, numbers, page numbers and kind and field names,
never page text or values (rule 6).

The harness that wires the job is the pipeline tests' own, so this runs from a development checkout.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import datetime as dt
import io
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import BedrockClient, ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.ai.strict import strict_limits, strict_schema
from app.core.config import AiSettings, ConfigError, ai_settings
from app.core.errors import ProcessingPaused
from app.core.packs import REPO, default_library
from app.evals import live_sample, live_score
from app.evals.silent_empty import find_silent_empty_pages
from app.features.pipeline import extract

TASK = "T-07b"
NEEDS_CLOUD = 2
SCRATCH_PORT = 57322
SPARE_SCRATCH_PORT = 57422  # a second scratch project, for when the first port is taken
CODES = ("gb-eaw", "clin-neg-breach", "general-practice")
EVAL = REPO / "evals" / CODES[0] / CODES[1] / CODES[2]
BUNDLE = EVAL / "bundles" / "synthetic-mrs-a"
PAGE_LINE = re.compile(r"^=== PAGE (\d+) ===$", re.MULTILINE)
_FALLBACK = re.compile(r"strict schema fallback: task=T-07b reason=(\w+)")
_MENDED = re.compile(r"task T-07b answer had off-list labels count=(\d+)")


@dataclass(frozen=True)
class Source:
    pages: Mapping[int, bytes] = field(repr=False)  # one-page PDFs by their number in the bundle
    recordings: Path  # recorded OCR, keyed by those bytes
    case: Mapping[str, Any] = field(repr=False)


@dataclass(frozen=True)
class Scratch:
    admin_dsn: str = field(repr=False)
    api_dsn: str = field(repr=False)
    worker_dsn: str = field(repr=False)
    auth_env: dict[str, str] = field(repr=False)


def check_scratch_dsn(dsn: str) -> None:
    """Only the scratch database: never the app's or the founder's."""
    parts = urlsplit(dsn)
    if parts.hostname not in {"127.0.0.1", "localhost"} or parts.port not in {SCRATCH_PORT, SPARE_SCRATCH_PORT}:
        raise ValueError(
            f"the live check runs only on the scratch database, port {SCRATCH_PORT} or {SPARE_SCRATCH_PORT}"
        )


@dataclass
class Call:
    pages: tuple[int, ...]  # as numbered in this run's bundle
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    answer: Mapping[str, Any] | None = field(default=None, repr=False)


# Set for the length of one call: asked before each request the live client sends for it.
_BEFORE_REQUEST: ContextVar[Callable[[], None] | None] = ContextVar("before_request", default=None)


def _metered(client: LiveAnthropic) -> None:
    """One call can be two requests (a 400 to a strict schema is resent plain inside the client). Each goes
    through `messages.stream`, so that is where they are counted; the client's own retries are off."""
    messages = client.client.messages
    send = messages.stream

    def stream(**params: Any) -> Any:
        if before := _BEFORE_REQUEST.get():
            before()
        return send(**params)

    messages.stream = stream  # type: ignore[method-assign]


class CappedClient:
    """The live client, held to T-07b and to `max_calls` requests."""

    def __init__(self, inner: BedrockClient, max_calls: int) -> None:
        self.inner = inner
        self.endpoint = inner.endpoint
        self.max_calls = max_calls
        self.calls: list[Call] = []
        self.sent = 0  # requests, a resend included
        self.capped = False
        self.over_limits = False
        self._running = 0
        if isinstance(inner, LiveAnthropic):
            _metered(inner)

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id != TASK:
            return ModelResponse(output={}, input_tokens=0, output_tokens=0, model_id=request.model_id)
        if self.sent >= self.max_calls:
            await self._stop()
        self.sent += 1  # this call's first request
        requests, refused = 0, False

        def before_request() -> None:
            nonlocal requests, refused
            requests += 1
            if requests == 1:
                return
            if self.sent >= self.max_calls:
                refused = True
                raise ProcessingPaused("model_unavailable")
            self.sent += 1

        call = Call(pages=tuple(int(n) for n in PAGE_LINE.findall(request.text)))
        self.calls.append(call)
        self.over_limits |= not strict_limits(strict_schema(request.schema)).within_limits
        self._running += 1
        started = time.monotonic()
        token = _BEFORE_REQUEST.set(before_request)
        try:
            answer = await self.inner.invoke(request)
        except ProcessingPaused:
            if not refused:
                raise
            answer = None
        finally:
            _BEFORE_REQUEST.reset(token)
            call.seconds = time.monotonic() - started
            self._running -= 1
        if answer is None:  # the resend would have passed the cap
            await self._stop()
        call.input_tokens, call.output_tokens = answer.input_tokens, answer.output_tokens
        call.answer = answer.output
        return answer

    async def _stop(self) -> NoReturn:
        self.capped = True
        while self._running:  # pausing the job cancels its other calls: let the paid ones finish
            await asyncio.sleep(0.02)
        raise ProcessingPaused("model_unavailable")


class _Lines(logging.Handler):
    """Counts the kit's and the client's own log lines about T-07b."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.fallbacks: collections.Counter[str] = collections.Counter()
        self.cut_off = 0
        self.mended = 0

    def emit(self, record: logging.LogRecord) -> None:
        line = record.getMessage()
        if found := _FALLBACK.search(line):
            self.fallbacks[found[1]] += 1
        if "task T-07b answer was cut off" in line:
            self.cut_off += 1
        if found := _MENDED.search(line):
            self.mended += int(found[1])


@contextmanager
def _listening() -> Iterator[_Lines]:
    handler = _Lines()
    logger = logging.getLogger("app")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


def _merged(pages: Sequence[bytes]) -> bytes:
    import pikepdf

    opened = [pikepdf.open(io.BytesIO(page)) for page in pages]  # must stay open until saved
    out = pikepdf.new()
    for source in opened:
        out.pages.extend(source.pages)
    buffer = io.BytesIO()
    out.save(buffer)
    return buffer.getvalue()


async def execute(
    *,
    sample: Sequence[int],
    source: Source,
    env: Mapping[str, str],
    scratch: Scratch,
    arm: str,
    max_calls: int,
    first_call_only: bool,
    client_factory: Callable[[AiSettings], BedrockClient],
) -> dict[str, Any]:
    from app.core.db import Database
    from app.core.email import OutboxMailer
    from app.features.pipeline import wiring
    from tests.repository.test_pipeline_support import harness, rekeyed_store
    from tests.support.files import local_storage
    from tests.support.packs import LAUNCH
    from tests.support.seed import Seed

    for dsn in (scratch.admin_dsn, scratch.api_dsn, scratch.worker_dsn):
        check_scratch_dsn(dsn)
    settings = replace(ai_settings(env), strict_flat_nulls=arm == "on")
    if not settings.direct_models:
        raise ConfigError("the live check needs AI_PRIMARY_PROVIDER=anthropic")
    client = CappedClient(client_factory(settings), min(1, max_calls) if first_call_only else max_calls)
    kit = AiKit(settings, None, direct=client)  # no second provider: a failure pauses, it is not paid twice
    size = extract.pages_per_call(settings.extraction_batch_size, kit.primary_limits.pages_per_call)
    run_pages = list(sample)[:size] if first_call_only else list(sample)
    originals = [source.pages[n] for n in run_pages]
    document = _merged(originals)
    case = source.case

    import psycopg

    api_db = Database(scratch.api_dsn, max_size=4)
    await api_db.open()
    storage = await local_storage(scratch.auth_env)
    try:
        with (
            tempfile.TemporaryDirectory() as folder,
            psycopg.connect(scratch.admin_dsn, autocommit=True) as admin,
            _listening() as lines,
        ):
            store = rekeyed_store(Path(folder) / "recordings", document, originals, source.recordings)
            seed = Seed(admin)
            expert = seed.person()
            case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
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
                names=case["case_names"],
                dates_of_birth=[dt.date.fromisoformat(case["dob"])],
            ) as h:
                services = wiring.current()
                services.kit = kit
                services.mailer = OutboxMailer()  # nothing leaves the machine
                await h.upload(document)
                statuses = await h.drain(timeout=3600)
                seconds = time.monotonic() - started
                read = await _read(h, run_pages)
            invalid = admin.execute(
                "select count(*) from app.ai_calls where case_id = %s and task_id = %s and outcome = 'invalid_output'",
                (case_id, TASK),
            ).fetchone()
    finally:
        await storage.aclose()
        await api_db.close()

    result = _report(client, lines, read, run_pages)
    result.update(
        arm=arm,
        partial=client.capped or set(statuses.values()) != {"done"},
        sample={"pages": list(sample)},
        prompt_version=extract.PROMPT_VERSION,
        batch_size=size,
        schema_over_strict_limits=client.over_limits,
    )
    result["errors"]["invalid_output"] = int(invalid[0]) if invalid else 0
    result["seconds"]["total"] = round(seconds, 1)
    if first_call_only:
        reasons = list(lines.fallbacks)
        answered = bool(client.calls) and client.calls[0].answer is not None
        result["first_call"] = {
            "accepted_strict": answered and not reasons,
            "fallback_reason": reasons[0] if reasons else None,
            "answered": answered,
        }
    return result


@dataclass
class _Read:
    """What the job stored, by the bundle's own page numbers."""

    facts: list[dict[str, Any]] = field(default_factory=list, repr=False)
    words: dict[int, list[tuple[str, str]]] = field(default_factory=dict, repr=False)
    struck: dict[int, set[str]] = field(default_factory=dict)
    analysed: dict[int, Mapping[str, Any]] = field(default_factory=dict, repr=False)
    low_confidence: int = 0


async def _read(h: Any, run_pages: Sequence[int]) -> _Read:
    from psycopg.rows import dict_row

    from tests.repository.test_pipeline_support import facts_of, page_words

    read = _Read()
    cursor = h.admin.cursor(row_factory=dict_row)
    for page in h.pages():
        number = run_pages[int(page["bundle_page_no"]) - 1]
        read.low_confidence += bool(page["unreadable"])
        analysis = cursor.execute(
            "select needs_human, availability_evidence from app.page_analysis"
            " where page_id = %s and extracted_at is not null",
            (page["id"],),
        ).fetchone()
        words = await page_words(h, page["id"])
        read.words[number] = [(word_id, text) for word_id, (text, _) in words.items()]
        read.struck[number] = {word_id for word_id, (_, struck) in words.items() if struck}
        if analysis is not None:
            read.analysed[number] = analysis
    for fact in facts_of(h):
        read.facts.append(
            {
                "page": run_pages[int(fact["bundle_page_no"]) - 1],
                "kind": fact["kind"],
                "value": fact["value"],
                "fields": fact["fields"],
                "event_date": fact["event_date"].isoformat() if fact["event_date"] else None,
                "date_basis": fact["date_basis"],
            }
        )
    return read


def _expected(name: str) -> Any:
    return json.loads((EVAL / "expected" / name).read_text())


def _field_names(schema: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(schema, Mapping):
        found.update(str(k) for k in schema.get("properties") or {})
        for value in schema.values():
            found |= _field_names(value)
    elif isinstance(schema, list):
        for value in schema:
            found |= _field_names(value)
    return found


def _spread(values: Sequence[float]) -> dict[str, float]:
    ordered = sorted(values)
    if not ordered:
        return {"p50": 0.0, "p95": 0.0}
    return {f"p{q}": round(ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)], 2) for q in (50, 95)}


def likeness(
    answer: Mapping[str, Any],
    words: Mapping[str, str],
    struck: set[str],
    stored: collections.Counter[tuple[str, str]],
) -> tuple[int, int, int]:
    """How like what was stored for its page an answer is: the facts it would have kept that were stored with the
    same kind and value, then with the same kind, then the fewer facts refused (a group asked again after a
    refusal keeps the later answer, which is the one with less refused).

    This stands in for the job's own choice; it does not replay it. Two answers that keep the same facts and
    refuse as many (the same facts cited by other words, or a second ask kept for its wider entries) are as like
    as each other, and the earlier one is scored."""
    sorted_ = extract.sort_facts(answer, words, struck)
    whole = collections.Counter((str(f.get("kind")), str(f.get("value"))) for f in sorted_.kept)
    kinds = collections.Counter(str(f.get("kind")) for f in sorted_.kept)
    stored_kinds: collections.Counter[str] = collections.Counter()
    for (kind, _), count in stored.items():
        stored_kinds[kind] += count
    return sum((whole & stored).values()), sum((kinds & stored_kinds).values()), -sorted_.refused


def most_like(answers: Sequence[Mapping[str, Any]], like: Callable[[Mapping[str, Any]], Any]) -> int:
    """The index of the answer most like what was stored (`like`), the earlier one of two as like; 0 for none."""
    scores = [like(answer) for answer in answers]
    return max(range(len(scores)), key=lambda i: (scores[i], -i)) if scores else 0


def standing(
    calls: Sequence[Call], run_pages: Sequence[int], like: Callable[[int, Mapping[str, Any]], Any]
) -> dict[int, Mapping[str, Any]]:
    """Each page's answer that the run kept. A page asked again keeps its first answer unless the later one is
    better, so the one that stands is the one most like what was stored for the page (`like`), and the earlier
    one when they are as like as each other. An answer for a page its call did not ask about is never looked up
    by the job, so it is not scored."""
    asked: dict[int, list[Mapping[str, Any]]] = collections.defaultdict(list)
    for call in calls:
        for number, answer in extract.pages_of(call.answer).items():
            if number not in call.pages or not 1 <= number <= len(run_pages):
                continue
            asked[run_pages[number - 1]].append(answer)
    return {page: given[most_like(given, partial(like, page))] for page, given in asked.items()}


def _report(client: CappedClient, lines: _Lines, read: _Read, run_pages: Sequence[int]) -> dict[str, Any]:
    pack = default_library().combine(*CODES)
    scored = sorted(read.analysed)
    truth = [f for f in _expected("facts.json") if f["page"] in read.analysed]
    facts = live_score.fact_metrics([f for f in read.facts if f["page"] in read.analysed], truth)

    answers: list[Mapping[str, Any]] = []
    checked = passed = refused = struck_out = 0
    availability = collections.Counter(kept=0, dropped=0)
    references = collections.Counter(kept=0, dropped=0)
    referred: dict[int, int] = {}
    kept_for: collections.defaultdict[int, collections.Counter[tuple[str, str]]] = collections.defaultdict(
        collections.Counter
    )
    for fact in read.facts:
        kept_for[fact["page"]][(str(fact["kind"]), str(fact["value"]))] += 1

    def like(page: int, answer: Mapping[str, Any]) -> tuple[int, int, int]:
        return likeness(answer, dict(read.words.get(page, [])), read.struck.get(page, set()), kept_for[page])

    for page, answer in standing(client.calls, run_pages, like).items():
        ordered, struck = read.words.get(page, []), read.struck.get(page, set())
        words = dict(ordered)
        answers.append(answer)
        sorted_facts = extract.sort_facts(answer, words, struck)
        passed += len(sorted_facts.kept)
        refused += sorted_facts.refused
        struck_out += sorted_facts.struck
        checked += len(sorted_facts.kept) + sorted_facts.refused
        items = list(answer.get("availability_evidence") or [])
        kept = len(extract.sort_evidence(answer, ordered, struck, pack))
        availability.update(kept=kept, dropped=len(items) - kept)
        cited = [list(r.get("word_ids") or []) for r in answer.get("references_out") or []]
        good = sum(1 for ids in cited if ids and all(i in words for i in ids))
        references.update(kept=good, dropped=len(cited) - good)
        referred[page] = good

    pages = {p["page"]: p for p in _expected("pages.json")}
    wanted_availability = found_availability = wanted_references = found_references = 0
    for number in scored:
        stored = collections.Counter(
            (e.get("kind"), e.get("date")) for e in read.analysed[number]["availability_evidence"] or []
        )
        wanted = collections.Counter((e["kind"], e.get("date")) for e in pages[number].get("availability") or [])
        wanted_availability += sum(wanted.values())
        found_availability += sum((stored & wanted).values())
        refs = len(pages[number].get("references_out") or [])
        wanted_references += refs
        found_references += min(refs, referred.get(number, 0))

    per_page = collections.Counter(f["page"] for f in read.facts)
    silent = find_silent_empty_pages(
        [
            {
                "page": n,
                "countable_words": sum(
                    1 for i, t in read.words[n] if i not in read.struck[n] and any(c.isalnum() for c in t)
                ),
                "facts": per_page[n],
                "needs_human": bool(read.analysed[n]["needs_human"]),
            }
            for n in scored
        ]
    )
    couldnt_read = sum(1 for n in scored if read.analysed[n]["needs_human"])
    known = _field_names(extract.output_schema(pack))
    nothing: collections.Counter[str] = collections.Counter()
    for name, count in live_score.null_like(answers).items():
        nothing[name if name.removeprefix("entry.") in known else "other"] += count
    answered = [c for c in client.calls if c.answer is not None]
    fallbacks = sum(lines.fallbacks.values())
    return {
        "calls": {
            "sent": client.sent,
            "answered": len(answered),
            "accepted_strict": max(0, len(answered) - fallbacks),
            "fallback_lines": dict(lines.fallbacks),
        },
        "facts": facts,
        "provenance": {
            "pass_rate": round(passed / checked, 4) if checked else 0.0,
            "refused": refused,
            "crossed_out": struck_out,
        },
        "null_like": dict(nothing),
        "availability": dict(availability),
        "references": dict(references),
        "errors": {"output_truncated": lines.cut_off, "mended_labels": lines.mended},
        "pages": {
            "sampled": len(run_pages),
            "scored": len(scored),
            "couldnt_read": couldnt_read,
            "low_confidence": read.low_confidence,
            "silent_empty": list(silent.pages),
        },
        "tokens": {
            "input": sum(c.input_tokens for c in answered),
            "output": sum(c.output_tokens for c in answered),
            "input_per_call": _spread([c.input_tokens for c in answered]),
            "output_per_call": _spread([c.output_tokens for c in answered]),
            "input_per_page": _spread([c.input_tokens / max(1, len(c.pages)) for c in answered]),
            "output_per_page": _spread([c.output_tokens / max(1, len(c.pages)) for c in answered]),
        },
        "seconds": {
            "per_call": _spread([c.seconds for c in answered]),
            "per_page": _spread([c.seconds / max(1, len(c.pages)) for c in answered]),
        },
        "accuracy": live_score.accuracy(
            facts,
            provenance=(passed, checked),
            availability=(found_availability, wanted_availability),
            references=(found_references, wanted_references),
            pages_read=(len(scored) - couldnt_read, len(scored)),
        ),
    }


def _scratch_from(folder: Path) -> Scratch:
    """The scratch project's own keys, from `supabase status`; never printed."""
    done = subprocess.run(  # noqa: S603
        ["supabase", "status", "-o", "env"],  # noqa: S607
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )
    values = {k: v.strip().strip('"') for k, _, v in (line.partition("=") for line in done.stdout.splitlines()) if v}
    if done.returncode != 0 or "DB_URL" not in values:
        raise ConfigError("`supabase status` failed in --scratch-dir; is the scratch project running?")
    admin = values["DB_URL"]
    check_scratch_dsn(admin)
    parts = urlsplit(admin)
    at = f"127.0.0.1:{parts.port}{parts.path}?sslmode=disable"
    return Scratch(
        admin_dsn=admin,
        api_dsn=f"postgresql://app_api:app_api_local@{at}",
        worker_dsn=f"postgresql://app_worker:app_worker_local@{at}",
        auth_env={
            "SUPABASE_URL": values["API_URL"],
            "SUPABASE_ANON_KEY": values["ANON_KEY"],
            "SUPABASE_SERVICE_ROLE_KEY": values["SERVICE_ROLE_KEY"],
            "APP_ORIGIN": "https://app.test",
        },
    )


def _bundle_source() -> Source:
    from app.core.pdf import split_pages

    records = BUNDLE / "records.pdf"
    if not records.is_file() or not (BUNDLE / "recordings").is_dir():
        raise ConfigError("the synthetic bundle is missing: run `make eval-data` first")
    return Source(
        pages=dict(enumerate(split_pages(records.read_bytes()), start=1)),
        recordings=BUNDLE / "recordings",
        case=_expected("case.json"),
    )


def _check_out(out: Path) -> None:
    """A result that cannot be written is found out before the run is paid for, not after; and a path that
    already holds something is refused, so no run, and no failure before a run, costs an earlier paid result."""
    if out.exists() or not out.parent.is_dir() or not os.access(out.parent, os.W_OK):
        raise ValueError(
            f"--out {out} cannot be used: it is already there (an earlier result is never written over),"
            " or its folder is missing or read-only"
        )


def keep(out: Path, run: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Write the run's result to `out`. A run that fails leaves a result marked partial there, naming the
    kind of failure and none of its words (they can carry page text)."""
    try:
        result = run()
    except BaseException as problem:
        with contextlib.suppress(OSError):  # a marker that cannot be written must not hide what went wrong
            out.write_text(json.dumps({"partial": True, "failed": type(problem).__name__}))
        raise
    out.write_text(json.dumps(result, indent=1, sort_keys=True, default=str))
    return result


def command(args: argparse.Namespace, env: Mapping[str, str] | None) -> int:
    source_env = dict(os.environ if env is None else env)
    if not args.confirm_paid:
        print("extraction-live makes paid model calls: it runs only with --confirm-paid", file=sys.stderr)
        return NEEDS_CLOUD
    missing = [
        flag
        for flag, value in (
            ("--arm", args.arm),
            ("--max-calls", 1 if args.first_call_only else args.max_calls),
            ("--out", args.out),
            ("--scratch-dir", args.scratch_dir),
        )
        if value is None
    ]
    if missing:
        print(f"extraction-live needs {' '.join(missing)}", file=sys.stderr)
        return NEEDS_CLOUD
    try:
        _check_out(args.out)
        settings = ai_settings(source_env)
        if not settings.direct_models:
            raise ConfigError("AI_PRIMARY_PROVIDER=anthropic is not set")
        sample = live_sample.select(EVAL / "expected", args.pages)
        scratch = _scratch_from(args.scratch_dir)
        source = _bundle_source()
    except (ConfigError, ValueError) as problem:
        print(f"extraction-live cannot run: {problem}", file=sys.stderr)
        return NEEDS_CLOUD
    print(f"sample: {len(sample.pages)} pages in {len(sample.styles)} styles")
    for style, count in sample.styles.items():
        print(f"  {style}: {count}")
    for name in [n for n in os.environ if n.startswith(("DATABASE_URL", "SUPABASE_", "RESEND_", "SENTRY_"))]:
        del os.environ[name]  # nothing in this run may reach the app's own database or services
    os.environ["KEY_PROVIDER"] = "local"  # the run seals with a throwaway key

    def whole_run() -> dict[str, Any]:
        found = asyncio.run(
            execute(
                sample=sample.pages,
                source=source,
                env=source_env,
                scratch=scratch,
                arm=args.arm,
                max_calls=1 if args.max_calls is None else args.max_calls,  # None: --first-call-only
                first_call_only=args.first_call_only,
                client_factory=lambda settings: LiveAnthropic(settings, source_env["ANTHROPIC_API_KEY"].strip()),
            )
        )
        found["sample"]["styles"] = sample.styles
        return found

    result = keep(args.out, whole_run)
    calls = result["calls"]
    print(
        f"calls sent={calls['sent']} answered={calls['answered']} accepted_strict={calls['accepted_strict']}"
        f" fallbacks={calls['fallback_lines']} output_tokens={result['tokens']['output']}"
    )
    if args.first_call_only:
        print(f"first call: {result['first_call']}")
        return 0 if result["first_call"]["answered"] else 1
    print(f"partial={result['partial']} recall={result['accuracy']['recall']}")
    return 1 if result["partial"] else 0


def compare_command(before: Path, after: Path) -> int:
    table, passed = live_score.compare(json.loads(before.read_text()), json.loads(after.read_text()))
    print(f"{'metric':40} {'first':>8} {'second':>8}")
    for name, old, new, verdict in table:
        shown = ["-" if v is None else f"{v:.4f}" for v in (old, new)]
        print(f"{name:40} {shown[0]:>8} {shown[1]:>8} {verdict}")
    print("PASS" if passed else "FAIL (a metric is lower, a run is partial or one call only, or the pages differ)")
    return 0 if passed else 1
