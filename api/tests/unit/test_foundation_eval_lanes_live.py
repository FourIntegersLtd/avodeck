"""The one paid run (work package P1h): its refusals, money limit, first-call check, saved file and figures.

Every model here is a stand-in; nothing reaches the network. All words and numbers are made up.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelResponse
from app.core.config import ANTHROPIC_ENDPOINT
from app.core.errors import ProcessingPaused
from app.evals import lanes_live, lanes_report, run

pytestmark = pytest.mark.anyio

HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-4-6"
SECRET_WORD = "zzsecretpagewordzz"
KEY = "sk-ant-not-a-real-key"


def request(n: int, model: str = HAIKU, task: str = "T-07b", max_tokens: int = 1000) -> ModelRequest:
    text = f"=== PAGE {n} ===\n> p{n}w1 {SECRET_WORD}"
    return ModelRequest(
        model_id=model,
        system="s",
        context={},
        text=text,
        schema={"type": "object"},
        max_tokens=max_tokens,
        task_id=task,
    )


class Slow:
    endpoint = ANTHROPIC_ENDPOINT

    def __init__(self, output_tokens: int = 1000, fail: BaseException | None = None) -> None:
        self.output_tokens, self.fail = output_tokens, fail
        self.sent: list[ModelRequest] = []
        self.open = self.widest = 0
        self.first_sent, self.release = asyncio.Event(), asyncio.Event()
        self.release.set()

    async def invoke(self, sent: ModelRequest) -> ModelResponse:
        self.sent.append(sent)
        self.open += 1
        self.widest = max(self.widest, self.open)
        self.first_sent.set()
        await self.release.wait()
        for _ in range(10):  # long enough in turns, not in time, for the other calls to be open too
            await asyncio.sleep(0)
        self.open -= 1
        if self.fail is not None:
            raise self.fail
        return ModelResponse(output={"pages": []}, input_tokens=100, output_tokens=self.output_tokens)


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def client(tmp_path: Path, inner: Any, limit_usd: float) -> lanes_live.MeteredClient:
    return lanes_live.MeteredClient(inner, lanes_live.Meter(limit_usd), lanes_live.Saver(tmp_path / "run.jsonl"))


# --- the command refuses ----------------------------------------------------------------------------


def argv(tmp_path: Path, *flags: str) -> list[str]:
    out = str(tmp_path / "run.jsonl")
    return ["--task", "lanes-live", "--max-pounds", "20", "--out", out, "--scratch-dir", str(tmp_path), *flags]


@pytest.mark.parametrize("flags", [[], ["--recorded", "--confirm-paid"]])
def test_it_refuses_with_neither_flag_and_with_both(tmp_path: Path, flags: list[str]) -> None:
    assert run.main(argv(tmp_path, *flags), env={}) == run.NEEDS_CLOUD
    assert not (tmp_path / "run.jsonl").exists()


def test_it_refuses_a_bedrock_provider(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for flag, env in (
        ("--recorded", {"AI_PRIMARY_PROVIDER": "bedrock"}),
        ("--confirm-paid", {"AI_PRIMARY_PROVIDER": "bedrock", "ANTHROPIC_API_KEY": KEY}),
        ("--confirm-paid", {"ANTHROPIC_API_KEY": KEY}),  # a paid run says so itself
    ):
        assert run.main(argv(tmp_path, flag), env=env) == run.NEEDS_CLOUD
    said = capsys.readouterr()
    assert "AI_PRIMARY_PROVIDER" in said.err and KEY not in said.err + said.out


def test_it_refuses_an_out_file_that_exists(tmp_path: Path) -> None:
    (tmp_path / "run.jsonl").write_text("earlier\n")
    assert run.main(argv(tmp_path, "--recorded"), env={}) == run.NEEDS_CLOUD
    assert (tmp_path / "run.jsonl").read_text() == "earlier\n"


def test_it_refuses_a_database_that_is_not_the_scratch_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Status:
        returncode = 0
        stdout = 'DB_URL="postgresql://postgres:postgres@127.0.0.1:55322/postgres"\n'

    monkeypatch.setattr("app.evals.extraction_live.subprocess.run", lambda *a, **k: Status())
    assert run.main(argv(tmp_path, "--recorded"), env={}) == run.NEEDS_CLOUD
    assert "scratch database" in capsys.readouterr().err
    assert not (tmp_path / "run.jsonl").exists()


def test_the_run_environment_takes_only_thresholds_from_the_caller() -> None:
    env = lanes_live.run_env({"LANE_QA_SAMPLE_RATE": "0.5", "BEDROCK_ENDPOINT": "https://elsewhere", "X": "1"})
    assert env["PIPELINE_LANES"] == env["PIPELINE_PROGRESSIVE_READY"] == "1"
    assert env["AI_PRIMARY_PROVIDER"] == "anthropic" and env["LANE_QA_SAMPLE_RATE"] == "0.5"
    assert "X" not in env and "elsewhere" not in env["BEDROCK_ENDPOINT"]


# --- the money limit ---------------------------------------------------------------------------------


def test_the_prices_are_dated_and_a_call_is_costed_with_its_cache_tokens() -> None:
    assert lanes_live.PRICED_ON and lanes_live.USD_PER_GBP > 0
    usage = lanes_live.Usage(input=1_000_000, output=1_000_000, cache_write=1_000_000, cache_read=1_000_000)
    assert lanes_live.cost_usd(SONNET, usage) == pytest.approx(3 + 15 + 3.75 + 0.30)
    assert lanes_live.cost_usd(HAIKU, usage) == pytest.approx(0.10 + 0.50 + 0.125 + 0.01)
    assert lanes_live.worst_cost_usd(request(1, SONNET, max_tokens=16000)) >= 16000 * 15 / 1e6


async def test_the_limit_holds_with_many_calls_open_at_once(tmp_path: Path) -> None:
    inner = Slow(output_tokens=1000)
    one = lanes_live.worst_cost_usd(request(0, SONNET))
    limit = one * 6
    capped = client(tmp_path, inner, limit)
    done = await asyncio.gather(*(capped.invoke(request(n, SONNET)) for n in range(40)), return_exceptions=True)
    refused = [d for d in done if isinstance(d, ProcessingPaused)]
    assert refused and len(inner.sent) + len(refused) == 40
    spent = sum(lanes_live.cost_usd(SONNET, lanes_live.Usage(100, 1000)) for _ in inner.sent)
    assert capped.meter.spent == pytest.approx(spent) and capped.meter.spent <= limit
    assert capped.meter.peak <= limit + 1e-12, "spent plus every open call's worst never passes the limit"
    assert capped.meter.stopped == "money_limit" and inner.open == 0


async def test_a_call_that_could_pass_the_limit_is_not_sent(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, lanes_live.worst_cost_usd(request(1, SONNET)) * 0.99)
    with pytest.raises(ProcessingPaused):
        await capped.invoke(request(1, SONNET))
    assert inner.sent == [] and capped.meter.spent == 0


async def test_a_stop_at_the_limit_leaves_the_paid_answers_saved(tmp_path: Path) -> None:
    one = lanes_live.worst_cost_usd(request(0, SONNET))
    capped = client(tmp_path, Slow(output_tokens=1000), one * 1.5)
    with pytest.raises(ProcessingPaused):
        for n in range(1000):
            await capped.invoke(request(n, SONNET))
    saved = [x for x in lines(tmp_path / "run.jsonl") if x["type"] == "answer"]
    assert saved and len(saved) == len(capped.records)
    assert saved[0]["usage"]["output"] == 1000 and saved[0]["output"] == {"pages": []}
    assert SECRET_WORD not in (tmp_path / "run.jsonl").read_text(), "requests are kept as hashes"


async def test_only_the_known_tasks_are_sent(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 10)
    for task in ("T-07c", "T-10", None):
        answer = await capped.invoke(request(1, task=task))  # type: ignore[arg-type]
        assert answer.output == {} and answer.input_tokens == 0
    await capped.invoke(request(2, task="T-07s"))
    assert [r.task_id for r in inner.sent] == ["T-07s"] and capped.not_sent == {"T-07c": 1, "T-10": 1, "None": 1}
    with pytest.raises(ValueError, match="priced"):
        await capped.invoke(request(3, model="claude-unknown"))


# --- the first call of each model --------------------------------------------------------------------


async def test_the_first_request_for_each_model_goes_alone(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    inner.release.clear()
    first = asyncio.gather(*(capped.invoke(request(n)) for n in range(5)))
    await inner.first_sent.wait()
    for _ in range(20):  # every other call has had its turn to run
        await asyncio.sleep(0)
    assert len(inner.sent) == 1
    inner.release.set()
    await first
    assert len(inner.sent) == 5 and inner.widest == 4


async def test_a_refused_first_call_stops_at_once_and_leaves_a_saved_file(tmp_path: Path) -> None:
    inner = Slow(fail=ModelRequestRefused("invalid_request_error").annotated(status=400))
    capped = client(tmp_path, inner, 100)
    done = await asyncio.gather(*(capped.invoke(request(n)) for n in range(8)), return_exceptions=True)
    assert all(isinstance(d, ProcessingPaused) for d in done)
    assert len(inner.sent) == 1 and capped.meter.spent == 0 and capped.meter.stopped == "first_call_refused"
    assert [x["type"] for x in lines(tmp_path / "run.jsonl")] == ["failed"]


async def test_a_later_refusal_costs_one_page_not_the_run(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    await capped.invoke(request(1))
    inner.fail = ModelRequestRefused("refusal")
    assert (await capped.invoke(request(2))).output == {}
    assert capped.meter.stopped is None


# --- saving and replaying ----------------------------------------------------------------------------


async def test_a_crash_keeps_every_answer_and_a_replay_returns_them(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    await capped.invoke(request(1))
    inner.fail = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        await capped.invoke(request(2))
    with (tmp_path / "run.jsonl").open("a") as out:
        out.write('{"type": "answer", "key": "cut off by a ha')  # the machine died mid-line
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    again = await replay.invoke(request(1))
    assert (again.output, again.input_tokens, again.output_tokens) == ({"pages": []}, 100, 1000)
    assert (await replay.invoke(request(2))).output == {} and replay.unanswered == 1


# --- the figures -------------------------------------------------------------------------------------


def test_with_no_data_every_figure_says_not_measured() -> None:
    figures = lanes_report.figures({}, [], {"pages": [], "facts": []})
    assert figures
    for figure in figures:
        assert figure["value"] is None or figure["whole"], figure["name"]
    shown = lanes_report.render(figures).splitlines()
    for name in ("recall.blended", "precision.blended", "router.recall_from_blind_sample", "sweep.recall"):
        assert any(line.startswith(f"{name}: not measured") for line in shown), name
    assert "%" not in "".join(shown) and "nan" not in "".join(shown).lower()


def test_a_figure_shows_its_count_and_gate() -> None:
    line = lanes_report.render([lanes_report.figure("recall", 9, 10, gate=0.90)])
    assert "9 of 10" in line and "0.90" in line and "ok" in line
    assert "FAIL" in lanes_report.render([lanes_report.figure("recall", 8, 10, gate=0.90)])
    assert "not measured" in lanes_report.render([lanes_report.figure("recall", 0, 0, gate=0.90)])


def test_a_date_as_printed_is_the_same_field_as_the_gold_date() -> None:
    wanted = {"page": 1, "kind": "result", "value": "made up", "quote": "made up", "fields": {"date": "2010-11-13"}}
    found = {**wanted, "fields": {"date": "13.11.2010"}, "word_ids": ["p1w1"], "lane": "lane1"}
    state = {"pages": {"1": {"words": [], "source_type": "x"}}, "facts": [found]}
    truth = {"facts": [wanted], "read_date": lambda text: "2010-11-13" if text == "13.11.2010" else None}
    association = next(f for f in lanes_report.figures(state, [], truth) if f["name"] == "field_association")
    assert (association["part"], association["whole"]) == (1, 1)
