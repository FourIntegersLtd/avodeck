"""The paid screening benchmark (P8), tested offline: the real request, request shape, limiter and answer checks,
with only the boto object inside the live client replaced. Nothing here reaches AWS, and every record is made up.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, ConnectionClosedError, ReadTimeoutError

from app.core.ai import pii
from app.core.ai.bedrock_live import AwsCredentials, LiveBedrock
from app.core.config import AiSettings
from app.evals import focus_benchmark, run
from tests.support.ai import cell_env
from tests.support.live_ai import AWS_KEYS

SONNET = "anthropic.claude-sonnet-5-6-test-v1:0"
HAIKU = "anthropic.claude-haiku-5-5-test-v1:0"
MARKER = "Zzyxmarker"
PRICES = ["--price", "sonnet=3,15", "--price", "haiku=1,5", "--price-source", "made up for tests"]
# Haiku is a model lane's model (ADR 0049), which the cell may call only while lanes are on and the lane has a quota.
QUOTA = ("INPUT_TPM", "RPM", "CONCURRENCY", "BURST", "MAX_TOKENS_BATCH", "MAX_TOKENS_SWEEP", "MAX_TOKENS_RETRY",
         "MAX_RESERVATION", "MAX_IN_FLIGHT")  # fmt: skip
LANE = {f"BEDROCK_LANE3_{name}": "100000" for name in QUOTA}
ENV = cell_env(BEDROCK_SONNET_MODEL_ID=SONNET, PIPELINE_LANES="true", BEDROCK_LANE3_MODEL_ID=HAIKU, **LANE, **AWS_KEYS)
ARMS = (1, 3, 5, 10)

Behaviour = Callable[[int, dict[str, Any]], "dict[str, Any] | None"]


@pytest.fixture(autouse=True)
def _environment_put_back() -> Iterator[None]:
    """The command removes the database and service variables from its own process, which here is the test run's:
    later tests need them."""
    before = dict(os.environ)
    yield
    os.environ.update(before)


def _error(code: str, status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": f"{MARKER} tokens"}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "Converse",
    )


def _answer(params: Mapping[str, Any], *, output_tokens: int = 50, stop: str = "tool_use") -> dict[str, Any]:
    text = params["messages"][0]["content"][1]["text"]
    entries = re.findall(r"^=== ENTRY (e\d+) ===$", text, re.MULTILINE)
    issues = re.findall(r"^- (i\d+):", text, re.MULTILINE)
    results = [{"entry": e, "issue_results": [{"issue": i, "grade": "none"} for i in issues]} for e in entries]
    return {
        "stopReason": stop,
        "usage": {"inputTokens": 900, "outputTokens": output_tokens},
        "output": {"message": {"content": [{"toolUse": {"name": "record_output", "input": {"results": results}}}]}},
    }


class Boto:
    """Stands in for the boto client inside the live client. `behaviour(n, params)` may answer or raise; None
    takes the ordinary valid answer."""

    def __init__(self, behaviour: Behaviour | None = None, count: Exception | None = None) -> None:
        self.behaviour = behaviour
        self.count = count
        self.sent: list[dict[str, Any]] = []
        self.counted = 0
        self.environ: list[str] = []
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        return len(self.sent) + self.counted

    def _note_environment(self) -> None:
        self.environ += [k for k in os.environ if k.startswith(("DATABASE_URL", "SUPABASE_", "SENTRY_", "RESEND_"))]

    def converse(self, **params: Any) -> dict[str, Any]:
        with self._lock:
            self.sent.append(params)
            n = len(self.sent)
            self._note_environment()
        found = self.behaviour(n, params) if self.behaviour else None
        return found if found is not None else _answer(params)

    def count_tokens(self, **params: Any) -> dict[str, Any]:
        with self._lock:
            self.counted += 1
            self._note_environment()
        if self.count is not None:
            raise self.count
        return {"inputTokens": 900}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def stand_in(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Boto]:
    def make(behaviour: Behaviour | None = None, count: Exception | None = None) -> Boto:
        boto = Boto(behaviour, count)

        def client(settings: AiSettings, env: Mapping[str, str]) -> LiveBedrock:
            live = LiveBedrock(
                settings, AwsCredentials(AWS_KEYS["AWS_ACCESS_KEY_ID"], AWS_KEYS["AWS_SECRET_ACCESS_KEY"])
            )
            live.client = boto
            return live

        clock = Clock()
        monkeypatch.setattr(focus_benchmark, "live_client", client)
        monkeypatch.setattr(focus_benchmark, "clock", clock)
        monkeypatch.setattr(focus_benchmark, "sleep", clock.sleep)
        return boto

    return make


def bench(out: Path, *extra: str, calls: int = 500, usd: float = 1000.0, env: Mapping[str, str] = ENV) -> int:
    argv = ["--task", "focus-benchmark", "--confirm-paid", "--max-calls", str(calls), "--max-usd", str(usd)]
    return run.main([*argv, "--out", str(out), "--repeats", "2", *PRICES, *extra], env=env)


def report(out: Path) -> dict[str, Any]:
    assert out.with_suffix(".md").read_text().strip()
    return dict(json.loads(out.read_text()))


def rows(out: Path, kind: str, role: str = "sonnet") -> list[dict[str, Any]]:
    return [r for r in report(out)["requests"] if r["kind"] == kind and r["role"] == role]


def test_a_whole_run_measures_every_arm_sonnet_first(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    out = tmp_path / "bench.json"

    assert bench(out) == 0

    found = report(out)
    assert found["partial"] is False and found["stopped"] is None
    arms = [(r["role"], r["entries"]) for r in found["requests"] if r["kind"] == "arm"]
    assert arms == [(role, n) for role in ("sonnet", "haiku") for n in ARMS for _ in range(2)]
    one = rows(out, "arm")[0]
    assert one["outcome"] == "accepted" and one["entries_accepted"] == 1 and one["issues"] == 10
    assert one["input_tokens"] == 900 and one["output_tokens"] == 50 and one["stop_reason"] == "tool_use"
    assert one["estimated_input_tokens"] > 0 and one["latency_s"] >= 0 and one["limiter_wait_s"] >= 0
    assert one["thinking_tokens"] is None
    assert sum(r["limiter_wait_s"] for r in rows(out, "arm")) > 0  # the limiter's five a minute is kept
    assert len(rows(out, "burst")) == focus_benchmark.BURST
    assert [r["outcome"] for r in rows(out, "probe_token_count")] == ["accepted"]
    assert rows(out, "probe_output_cap")[0]["max_tokens"] == 16_384
    assert {p["modelId"] for p in boto.sent} == {SONNET, HAIKU}
    assert found["calls_sent"] == boto.calls
    summary = [s for s in found["summary"] if s["role"] == "sonnet" and s["entries"] == 10]
    assert summary[0]["requests"] == 2 and summary[0]["accepted"] == 2
    assert summary[0]["latency_s"].keys() == {"median", "worst"}


def test_the_thinking_tokens_are_reported_when_the_client_gives_them(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    def thought(n: int, params: dict[str, Any]) -> dict[str, Any]:
        reply = _answer(params)
        reply["usage"]["reasoningTokens"] = 7
        return reply

    stand_in(thought)
    assert bench(tmp_path / "b.json") == 0
    assert rows(tmp_path / "b.json", "arm")[0]["thinking_tokens"] == 7


def test_nothing_is_sent_without_confirm_paid(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    argv = ["--task", "focus-benchmark", "--max-calls", "5", "--max-usd", "5", "--out", str(tmp_path / "b.json")]

    assert run.main([*argv, *PRICES], env=ENV) == 2
    assert boto.calls == 0 and not (tmp_path / "b.json").exists()


@pytest.mark.parametrize("missing", ["--max-calls", "--max-usd", "--out", "--price", "--price-source"])
def test_a_paid_run_needs_its_bounds_prices_and_a_place_to_write(
    stand_in: Callable[..., Boto], tmp_path: Path, missing: str
) -> None:
    boto = stand_in()
    given = {
        "--max-calls": "5",
        "--max-usd": "5",
        "--out": str(tmp_path / "b.json"),
        "--price": "sonnet=3,15",
        "--price-source": "made up",
    }
    argv = [part for flag, value in given.items() if flag != missing for part in (flag, value)]

    sonnet_only = cell_env(BEDROCK_SONNET_MODEL_ID=SONNET, **AWS_KEYS)  # so that the one price given is enough

    assert run.main(["--task", "focus-benchmark", "--confirm-paid", *argv], env=sonnet_only) == 2
    assert boto.calls == 0


def test_an_earlier_report_is_never_written_over(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"
    out.write_text("paid for")

    assert bench(out) == 2
    assert boto.calls == 0 and out.read_text() == "paid for"


def test_there_is_no_way_to_point_it_at_a_database(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()

    assert bench(tmp_path / "b.json", "--scratch-dir", str(tmp_path)) == 2
    assert boto.calls == 0


def test_nothing_is_sent_past_max_calls(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"

    assert bench(out, calls=5) == 1
    assert boto.calls == 5
    found = report(out)
    assert found["partial"] is True and found["stopped"] == "max_calls" and len(found["requests"]) == 5


def test_the_burst_is_held_to_max_calls(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    before_burst = 2 + len(ARMS) * 2

    assert bench(tmp_path / "b.json", calls=before_burst + 3) == 1
    assert boto.calls == before_burst + 3


def test_nothing_is_sent_when_one_worst_case_passes_max_usd(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"

    assert bench(out, usd=0.001) == 1
    assert boto.sent == []
    assert report(out)["stopped"] == "max_usd"


def test_requests_in_flight_count_against_max_usd(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    stand_in()
    assert bench(tmp_path / "all.json") == 0
    everything = report(tmp_path / "all.json")["requests"]
    first_burst = next(i for i, r in enumerate(everything) if r["kind"] == "burst")
    spent = sum(r["cost_usd"] for r in everything[:first_burst])
    worst = everything[first_burst]["worst_usd"]
    assert everything[first_burst]["cost_usd"] < worst / 4  # the real bill is far under the reservation

    boto = stand_in()
    out = tmp_path / "b.json"
    assert bench(out, usd=spent + worst * 3.5) == 1

    assert len(rows(out, "burst")) == 3  # the bill alone would have left room for all of them
    assert boto.calls == first_burst + 3
    assert report(out)["spent_usd"] <= spent + worst * 3.5


def test_dry_run_needs_no_credentials_and_sends_nothing(
    stand_in: Callable[..., Boto], capsys: pytest.CaptureFixture[str]
) -> None:
    boto = stand_in()

    assert run.main(["--task", "focus-benchmark", "--dry-run", *PRICES], env={}) == 0

    said = capsys.readouterr().out
    assert boto.calls == 0
    assert "sonnet" in said and "haiku" in said
    for entries in ARMS:
        assert re.search(rf"arm {entries} entries.*5 requests", said)
    assert "worst-case cost" in said and "made up for tests" in said and "60" in said  # 30 calls a model


def test_the_report_and_the_output_hold_no_text_from_a_record(
    stand_in: Callable[..., Boto],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = {
        "kind": "note",
        "source_type": "hospital",
        "event_date": "2021-01-05",
        "planted": False,
    }
    bundle = {
        "topic": "sepsis",
        "pack": {"jurisdiction": "gb-eaw", "case_type": "clin-neg-breach", "specialty": "general-practice"},
        "issue_text": f"{MARKER} failed to recognise sepsis.",
        "period": {"start": "2021-01-04", "end": "2021-01-18"},
        "entries": [{**entry, "id": f"m-{n}", "text": f"{MARKER} entry {n}"} for n in range(12)],
    }
    path = tmp_path / "planted.json"
    path.write_text(json.dumps(bundle))
    monkeypatch.setattr(focus_benchmark, "bundle_files", lambda: [path])

    def echo(n: int, params: dict[str, Any]) -> dict[str, Any] | None:
        if n % 3 == 0:
            raise _error(MARKER, 400)
        if n % 3 == 1:
            reply = _answer(params, stop="an_unlisted_stop_reason")
            reply["output"]["message"]["content"][0]["toolUse"]["input"] = {"results": MARKER}
            return reply
        return None

    boto = stand_in(echo, count=_error(MARKER, 400))
    out = tmp_path / "b.json"
    with caplog.at_level(logging.DEBUG):
        bench(out)

    assert MARKER in json.dumps(boto.sent[0]["messages"])  # the marker really was sent
    heard = capsys.readouterr()
    for text in (out.read_text(), out.with_suffix(".md").read_text(), heard.out, heard.err, caplog.text):
        assert MARKER not in text
    assert "an_unlisted_stop_reason" not in out.read_text()  # only the service's own listed reasons are kept
    assert not re.search(r"\bp\d+w\d+\b", out.read_text() + out.with_suffix(".md").read_text())


def test_identifiers_are_taken_out_by_pii_before_anything_is_sent(
    stand_in: Callable[..., Boto], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    real = pii.strip

    def strip(text: str, **kwargs: Any) -> Any:
        seen.append(text)
        return real(text, **kwargs)

    monkeypatch.setattr(pii, "strip", strip)
    boto = stand_in()

    assert bench(tmp_path / "b.json") == 0
    assert any("=== ENTRY e1 ===" in text for text in seen) and boto.calls


def test_a_refused_probe_is_a_result_and_the_arms_still_run(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    def refuse_the_big_cap(n: int, params: dict[str, Any]) -> None:
        if params["inferenceConfig"]["maxTokens"] > 8192:
            raise _error("ValidationException", 400)

    stand_in(refuse_the_big_cap, count=_error("ValidationException", 400))
    out = tmp_path / "b.json"

    assert bench(out) == 0
    for kind in ("probe_token_count", "probe_output_cap"):
        probe = rows(out, kind)[0]
        assert probe["outcome"] == "error" and probe["error_class"] and probe["error_code"] == "ValidationException"
    assert len(rows(out, "arm")) == len(ARMS) * 2


def test_a_429_is_kept_apart_from_other_busy_errors(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    def busy(n: int, params: dict[str, Any]) -> None:
        if n == 2:  # the first arm request (the cap probe is sent first)
            raise _error("ThrottlingException", 429)
        if n == 3:
            raise _error("ServiceUnavailableException", 503)

    stand_in(busy)
    out = tmp_path / "b.json"

    assert bench(out) == 1
    assert report(out)["incomplete"] == "sonnet: no answer at 1 entry"
    first, second = rows(out, "arm")[:2]
    assert first["outcome"] == "429" and first["error_code"] == "ThrottlingException" and first["cost_usd"] == 0
    assert second["outcome"] == "busy" and second["error_code"] == "ServiceUnavailableException"
    arm = next(s for s in report(out)["summary"] if s["role"] == "sonnet" and s["entries"] == 1)
    assert arm["rate_limited"] == 1 and arm["busy"] == 1


def test_a_cut_short_answer_and_a_wrong_one_are_told_apart(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    def odd(n: int, params: dict[str, Any]) -> dict[str, Any] | None:
        if n not in (2, 3):
            return None
        reply = _answer(params, output_tokens=8192 if n == 2 else 50, stop="max_tokens" if n == 2 else "tool_use")
        reply["output"]["message"]["content"][0]["toolUse"]["input"] = {}
        return reply

    stand_in(odd)
    out = tmp_path / "b.json"

    assert bench(out) == 0
    first, second = rows(out, "arm")[:2]
    assert first["outcome"] == "cut_short" and first["stop_reason"] == "max_tokens" and first["output_tokens"] == 8192
    assert second["outcome"] == "refused_by_check" and second["entries_accepted"] == 0


def test_a_crash_halfway_keeps_what_was_measured(
    stand_in: Callable[..., Boto], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "b.json"
    written: list[int] = []

    def crash(n: int, params: dict[str, Any]) -> None:
        if n == 4:
            written.append(len(report(out)["requests"]))  # already on disk before the run has ended
            raise RuntimeError(f"{MARKER} broke")

    stand_in(crash)

    assert bench(out) == 1
    found = report(out)
    assert written == [4] and len(found["requests"]) == 4
    assert found["partial"] is True and found["failed"] == "RuntimeError"
    assert MARKER not in out.read_text() + capsys.readouterr().err


def test_without_a_haiku_id_it_says_so_and_runs_sonnet(
    stand_in: Callable[..., Boto], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"

    assert bench(out, env=cell_env(BEDROCK_SONNET_MODEL_ID=SONNET, **AWS_KEYS)) == 0

    assert "haiku" in capsys.readouterr().out.lower()
    assert {p["modelId"] for p in boto.sent} == {SONNET}
    assert report(out)["models"]["haiku"] == {"run": False, "why": "no model id in the cell config"}


def test_the_database_and_service_variables_are_gone_before_any_request(
    stand_in: Callable[..., Boto], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("DATABASE_URL", "DATABASE_URL_DIRECT", "SUPABASE_URL", "RESEND_API_KEY", "SENTRY_DSN"):
        monkeypatch.setenv(name, "not-real")
    boto = stand_in()

    assert bench(tmp_path / "b.json") == 0
    assert boto.environ == []


def test_make_loads_the_env_file_as_start_does() -> None:
    makefile = (Path(__file__).parents[2] / "Makefile").read_text()
    lines = {m[1]: m[2] for m in re.finditer(r"^([a-z-]+):.*\n\t(.*)$", makefile, re.MULTILINE)}
    loads = lines["start"].split("poetry run")[0]

    assert lines["bench-focus"].startswith(loads)
    assert "--task focus-benchmark $(ARGS)" in lines["bench-focus"]


def test_the_arms_follow_the_jobs_own_sizes_and_limiter_estimate(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    stand_in()
    out = tmp_path / "b.json"

    assert bench(out, env={**ENV, "FOCUS_BATCH_OUTPUT_CAP_TOKENS": "4096", "FOCUS_BATCH_ISSUE_GROUP_SIZE": "3"}) == 0

    for row in rows(out, "arm"):
        assert row["max_tokens"] == 4096 and row["issues"] == 3
        # the limiter is admitted on the job's high estimate (two characters a token, the schema included)
        assert row["limiter_estimate_tokens"] >= 2 * row["estimated_input_tokens"]


@pytest.mark.parametrize("amount", ["nan", "inf", "-1", "0"])
def test_a_spend_limit_that_limits_nothing_is_refused(
    stand_in: Callable[..., Boto], tmp_path: Path, amount: str
) -> None:
    boto = stand_in()

    assert bench(tmp_path / "b.json", usd=float(amount)) == 2
    assert boto.calls == 0 and not (tmp_path / "b.json").exists()


def test_the_report_says_which_service_and_model_family_answered(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    stand_in()
    out = tmp_path / "b.json"

    assert bench(out, env={**ENV, "AI_PRIMARY_PROVIDER": "bedrock"}) == 0

    found = report(out)
    assert found["provider"] == "bedrock"
    assert found["models"] == {
        "sonnet": {"run": True, "family": "sonnet-5-6"},
        "haiku": {"run": True, "family": "haiku-5-5"},
    }
    table = out.with_suffix(".md").read_text()
    assert "Provider bedrock" in table and "sonnet-5-6" in table and "haiku-5-5" in table


def test_a_model_of_no_known_family_is_reported_as_not_run(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"
    unknown = "anthropic.claude-haiku-9-9-test-v1:0"

    assert bench(out, env={**ENV, "BEDROCK_LANE3_MODEL_ID": unknown}) == 0

    assert {p["modelId"] for p in boto.sent} == {SONNET}
    assert report(out)["models"]["haiku"] == {"run": False, "why": "no known request shape for its family"}


def test_a_model_the_service_does_not_have_is_reported_as_stopped(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    def gone(n: int, params: dict[str, Any]) -> None:
        if params["modelId"] == HAIKU:
            raise _error("ResourceNotFoundException", 404)

    stand_in(gone)
    out = tmp_path / "b.json"

    assert bench(out) == 0
    assert report(out)["models"]["haiku"] == {"run": False, "why": "the service does not offer it to this account"}


def test_the_dry_run_cost_is_the_worst_case_a_whole_run_reserves(
    stand_in: Callable[..., Boto], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stand_in()
    out = tmp_path / "b.json"
    assert bench(out) == 0
    reserved = sum(r["worst_usd"] for r in report(out)["requests"])
    capsys.readouterr()

    assert run.main(["--task", "focus-benchmark", "--dry-run", "--repeats", "2", *PRICES], env={}) == 0

    assert f"worst-case cost: ${reserved:.4f}" in capsys.readouterr().out


def test_the_burst_is_in_flight_all_at_once_on_a_small_machine(
    stand_in: Callable[..., Boto], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 1)  # the default pool would then be five threads
    together = threading.Barrier(focus_benchmark.BURST)
    first_of_burst = 1 + len(ARMS) * 2  # after the cap probe and the arms

    def meet(n: int, params: dict[str, Any]) -> None:
        if n > first_of_burst:
            together.wait(timeout=5)

    stand_in(meet)
    out = tmp_path / "b.json"

    assert bench(out, env=cell_env(BEDROCK_SONNET_MODEL_ID=SONNET, **AWS_KEYS)) == 0
    assert len(rows(out, "burst")) == focus_benchmark.BURST


def test_an_answer_cut_a_few_tokens_short_of_the_cap_counts_as_the_job_counts_it(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    def nearly(n: int, params: dict[str, Any]) -> dict[str, Any] | None:
        if n != 2:
            return None
        reply = _answer(params, output_tokens=8192 - 20)
        reply["output"]["message"]["content"][0]["toolUse"]["input"] = {}
        return reply

    stand_in(nearly)
    out = tmp_path / "b.json"

    assert bench(out) == 0
    assert rows(out, "arm")[0]["outcome"] == "cut_short"


@pytest.mark.parametrize(
    "timeout",
    [ReadTimeoutError(endpoint_url="https://example.invalid"), _error("ModelTimeoutException", 408)],
    ids=["client", "service"],
)
def test_a_timeout_counts_in_the_worst_latency_and_as_its_own_class(
    stand_in: Callable[..., Boto], tmp_path: Path, timeout: Exception
) -> None:
    def slow(n: int, params: dict[str, Any]) -> None:
        if n == 2:  # the first arm request (the cap probe is sent first)
            time.sleep(0.3)
            raise timeout

    stand_in(slow)
    out = tmp_path / "b.json"

    assert bench(out) == 0

    first = rows(out, "arm")[0]
    assert first["outcome"] == "timed_out" and first["latency_s"] >= 0.3
    assert first["cost_usd"] == first["worst_usd"]  # it may have run, so it is charged at its worst
    arm = next(s for s in report(out)["summary"] if s["role"] == "sonnet" and s["entries"] == 1)
    assert arm["latency_s"]["worst"] == first["latency_s"]
    assert arm["timed_out"] == 1 and arm["busy"] == 0 and arm["errors"] == 0 and arm["rate_limited"] == 0
    assert "timed_out" in out.with_suffix(".md").read_text()


def test_a_model_the_cell_may_not_call_is_reported_and_the_other_arm_runs(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"

    assert bench(out, env={**ENV, "PIPELINE_LANES": "false"}) == 0

    assert {p["modelId"] for p in boto.sent} == {SONNET}
    found = report(out)
    assert found["failed"] is None and found["partial"] is False
    assert found["models"]["haiku"] == {"run": False, "why": "the cell may not call it: is PIPELINE_LANES on?"}
    assert [r["role"] for r in found["requests"] if r["role"] == "haiku"] == []
    assert boto.counted == 1  # not even the token count is asked of it
    assert len(rows(out, "arm")) == len(ARMS) * 2


def test_a_first_model_of_no_known_family_leaves_the_second_to_run(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    boto = stand_in()
    out = tmp_path / "b.json"

    assert bench(out, env={**ENV, "BEDROCK_SONNET_MODEL_ID": "anthropic.claude-mystery-test-v1:0"}) == 0

    assert {p["modelId"] for p in boto.sent} == {HAIKU}
    assert report(out)["models"]["sonnet"] == {"run": False, "why": "no known request shape for its family"}
    assert len(rows(out, "arm", "haiku")) == len(ARMS) * 2


@pytest.mark.parametrize(
    ("code", "status"),
    [("ValidationException", 400), ("ThrottlingException", 429), ("AccessDeniedException", 403)],
)
def test_a_run_in_which_every_request_was_refused_is_incomplete(
    stand_in: Callable[..., Boto], tmp_path: Path, capsys: pytest.CaptureFixture[str], code: str, status: int
) -> None:
    def refuse(n: int, params: dict[str, Any]) -> None:
        raise _error(code, status)

    stand_in(refuse, count=_error(code, status))
    out = tmp_path / "b.json"

    assert bench(out) == 1

    found = report(out)
    assert found["partial"] is True and found["stopped"] is None and found["failed"] is None
    assert "sonnet" in found["incomplete"] and "haiku" in found["incomplete"]
    table = out.with_suffix(".md").read_text()
    assert "partial" in table.splitlines()[0] and found["incomplete"] in table
    assert found["incomplete"] in capsys.readouterr().out


def test_a_model_whose_every_arm_request_was_refused_makes_the_run_incomplete(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    def refuse_haiku(n: int, params: dict[str, Any]) -> None:
        if params["modelId"] == HAIKU:
            raise _error("ValidationException", 400)

    stand_in(refuse_haiku)
    out = tmp_path / "b.json"

    assert bench(out) == 1
    assert report(out)["incomplete"] == "haiku: no arm request was answered"
    assert len(rows(out, "arm")) == len(ARMS) * 2  # what sonnet measured is kept


def test_a_whole_run_says_nothing_is_missing(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    stand_in()
    out = tmp_path / "b.json"

    assert bench(out) == 0
    assert report(out)["incomplete"] is None


def test_dry_run_works_in_a_process_with_an_empty_environment() -> None:
    argv = [sys.executable, "-m", "app.evals.run", "--task", "focus-benchmark", "--dry-run", *PRICES]

    done = subprocess.run(argv, env={}, cwd=Path(__file__).parents[2], capture_output=True, text=True, timeout=120)

    assert done.returncode == 0, done.stderr[-500:]
    assert "total: 60 requests" in done.stdout and "worst-case cost: $" in done.stdout


def test_a_429_and_a_cut_short_answer_in_a_burst_leave_a_usable_report(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    first_of_burst = 2 + len(ARMS) * 2  # the cap probe and the arms come first

    def odd(n: int, params: dict[str, Any]) -> dict[str, Any] | None:
        if n == first_of_burst:
            raise _error("ThrottlingException", 429)
        if n == first_of_burst + 1:
            reply = _answer(params, output_tokens=8192, stop="max_tokens")
            reply["output"]["message"]["content"][0]["toolUse"]["input"] = {}
            return reply
        return None

    stand_in(odd)
    out = tmp_path / "b.json"

    assert bench(out, env=cell_env(BEDROCK_SONNET_MODEL_ID=SONNET, **AWS_KEYS)) == 0
    outcomes = sorted(r["outcome"] for r in rows(out, "burst"))
    assert outcomes == ["429", *["accepted"] * (focus_benchmark.BURST - 2), "cut_short"]


def test_a_model_lost_partway_is_incomplete_and_still_says_it_ran(
    stand_in: Callable[..., Boto], tmp_path: Path
) -> None:
    def lost(n: int, params: dict[str, Any]) -> None:
        if params["modelId"] == SONNET and n > 3:  # the cap probe and two arm requests are answered
            raise _error("AccessDeniedException", 403)

    stand_in(lost)
    out = tmp_path / "b.json"

    assert bench(out) == 1

    found = report(out)
    why = "the service does not offer it to this account"
    assert found["partial"] is True and found["incomplete"] == f"sonnet: {why}"
    assert found["models"]["sonnet"] == {"run": True, "family": "sonnet-5-6", "stopped": why}
    assert len(rows(out, "arm")) == 3 and len(rows(out, "arm", "haiku")) == len(ARMS) * 2
    table = out.with_suffix(".md").read_text()
    assert f"sonnet: run, family sonnet-5-6, then stopped: {why}" in table


def test_an_arm_with_no_answer_is_named_as_incomplete(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    def too_big(n: int, params: dict[str, Any]) -> None:
        if len(re.findall("=== ENTRY e", params["messages"][0]["content"][1]["text"])) in (5, 10):
            raise _error("ValidationException", 400)

    stand_in(too_big)
    out = tmp_path / "b.json"

    assert bench(out) == 1

    found = report(out)
    assert found["partial"] is True
    assert found["incomplete"] == "; ".join(f"{role}: no answer at 5, 10 entries" for role in ("sonnet", "haiku"))
    assert found["incomplete"] in out.with_suffix(".md").read_text()


def test_a_dropped_connection_is_its_own_class_and_no_latency(stand_in: Callable[..., Boto], tmp_path: Path) -> None:
    def dropped(n: int, params: dict[str, Any]) -> None:
        if n == 2:  # the first arm request
            time.sleep(0.3)
            raise ConnectionClosedError(endpoint_url="https://example.invalid")

    stand_in(dropped)
    out = tmp_path / "b.json"

    assert bench(out) == 0

    first, second = rows(out, "arm")[:2]
    assert first["outcome"] == "dropped" and first["error_class"] == "ConnectionClosedError"
    assert first["cost_usd"] == first["worst_usd"]  # it may have run
    arm = next(s for s in report(out)["summary"] if s["role"] == "sonnet" and s["entries"] == 1)
    assert arm["latency_s"] == {"median": second["latency_s"], "worst": second["latency_s"]}
    assert arm["dropped"] == 1 and arm["timed_out"] == 0 and arm["busy"] == 0 and arm["errors"] == 0
    assert "dropped" in out.with_suffix(".md").read_text()
