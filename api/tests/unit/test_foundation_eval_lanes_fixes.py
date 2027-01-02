"""First round of review findings on the one paid run (work package P1h). Every model is a stand-in or a mocked
transport; nothing reaches the network. All words and numbers are made up.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.config import ai_settings
from app.core.errors import ProcessingPaused
from app.evals import lanes_live, lanes_report, run
from app.evals.extraction_live import Source
from tests.support.live_ai import sse_events
from tests.unit.test_foundation_eval_lanes_live import HAIKU, KEY, SONNET, Slow, argv, client, lines, request

pytestmark = pytest.mark.anyio


# --- recorded answers a lane could have given ---------------------------------------------------------


async def test_the_recorded_answer_covers_the_whole_page_and_holds_every_mandatory_field(tmp_path: Path) -> None:
    words = "3 March 2019 Zzkalium 99 mmol/L zzfiller zzfiller Review next week".split()
    ids = [f"p1w{n}" for n in range(1, len(words) + 1)]
    facts = [
        {"kind": "result", "value": "Zzkalium 99 mmol/L", "word_ids": ids[3:6], "fields": {"test": "Zzkalium"}},
        {"kind": "consultation", "value": "Review next week", "word_ids": ids[8:], "fields": {}},
    ]
    answers = tmp_path / "answer"
    answers.mkdir()
    (answers / "t07b-records-p0001.json").write_text(
        json.dumps({"response": {"responses": [{"output": {"facts": facts, "entries": []}}]}})
    )
    stand_in = lanes_live.CommittedClient(Source(pages={}, recordings=tmp_path, case={}), [1])
    text = "=== PAGE 1 ===\n" + "\n".join(f"{'> ' if n in (0, 8) else ''}{ids[n]} {w}" for n, w in enumerate(words))
    sent = ModelRequest(model_id=HAIKU, system="s", context={}, text=text, schema={}, task_id="T-07b")
    page = (await stand_in.invoke(sent)).output["pages"][0]

    assert [(e["first_word_id"], e["last_word_id"]) for e in page["entries"]] == [(ids[0], ids[-1])]
    found = {f["kind"]: {x["name"]: x["word_ids"] for x in f["fields"]} for f in page["facts"]}
    assert {"test", "value"} <= set(found["result"])
    assert found["consultation"]["date"] == ids[:3]


# --- saved answers, page by page ----------------------------------------------------------------------


def pages_request(*numbers: int, model: str = SONNET) -> ModelRequest:
    text = "\n\n".join(f"=== PAGE {n} ===\n> p{n}w1 zzword{n}" for n in numbers)
    return ModelRequest(
        model_id=model, system="s", context={}, text=text, schema={"type": "object"}, max_tokens=1000, task_id="T-07b"
    )


class Pages(Slow):
    async def invoke(self, sent: ModelRequest) -> ModelResponse:
        await super().invoke(sent)
        asked = [int(x.split()[0]) for x in sent.text.split("=== PAGE ")[1:]]
        return ModelResponse(
            output={"pages": [{"page_no": n, "facts": []} for n in asked]}, input_tokens=100, output_tokens=1000
        )


async def test_a_saved_batch_answers_any_other_grouping_of_its_pages(tmp_path: Path) -> None:
    await client(tmp_path, Pages(), 100).invoke(pages_request(1, 2))
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    alone = await replay.invoke(pages_request(2))
    assert [p["page_no"] for p in alone.output["pages"]] == [2] and replay.unanswered == 0
    assert (alone.input_tokens, alone.output_tokens) == (50, 500)
    mixed = await replay.invoke(pages_request(2, 3))
    assert [p["page_no"] for p in mixed.output["pages"]] == [2] and replay.unanswered == 1


# --- resuming -----------------------------------------------------------------------------------------


async def test_a_resumed_run_sends_only_what_was_not_saved_and_counts_what_was_spent(tmp_path: Path) -> None:
    first = lanes_live.MeteredClient(
        Pages(), lanes_live.Meter(100), lanes_live.Saver(tmp_path / "a.jsonl"), lanes_live.Ledger(tmp_path / "a.jsonl")
    )
    await first.invoke(pages_request(1, 2))
    spent = first.meter.spent
    assert spent > 0 and lanes_live.spent_usd(tmp_path / "a.jsonl") == pytest.approx(spent)

    inner = Pages()
    carried = lanes_live.spent_usd(tmp_path / "a.jsonl")
    second = lanes_live.MeteredClient(
        inner,
        lanes_live.Meter(100, spent=carried),
        lanes_live.Saver(tmp_path / "b.jsonl"),
        lanes_live.Ledger(tmp_path / "b.jsonl", carried),
        resume=lanes_live.Saved(tmp_path / "a.jsonl"),
    )
    assert [p["page_no"] for p in (await second.invoke(pages_request(1))).output["pages"]] == [1]
    assert inner.sent == [] and second.meter.spent == pytest.approx(spent)
    both = await second.invoke(pages_request(2, 3))
    assert [p["page_no"] for p in both.output["pages"]] == [2, 3]
    assert len(inner.sent) == 1 and "PAGE 2" not in inner.sent[0].text
    assert second.meter.spent > spent
    assert lanes_live.spent_usd(tmp_path / "b.jsonl") == pytest.approx(second.meter.spent)
    again = lanes_live.ReplayClient(tmp_path / "b.jsonl")
    await again.invoke(pages_request(1, 2, 3))
    assert again.unanswered == 0, "the resumed file holds everything"


def test_a_call_that_never_came_back_counts_at_its_worst(tmp_path: Path) -> None:
    ledger = lanes_live.Ledger(tmp_path / "a.jsonl", 1.0)
    ledger.sent(2.0)
    ledger.settled(ledger.sent(3.0), 0.5)
    assert lanes_live.spent_usd(tmp_path / "a.jsonl") == pytest.approx(1.0 + 2.0 + 0.5)


def test_resume_is_refused_with_replay_or_without_its_spend_file(tmp_path: Path) -> None:
    saved = tmp_path / "earlier.jsonl"
    saved.write_text("{}\n")
    for more in (["--resume", str(saved)], ["--resume", str(saved), "--replay", str(saved)]):
        assert run.main(argv(tmp_path, "--recorded", *more), env={}) == run.NEEDS_CLOUD
    assert not (tmp_path / "run.jsonl").exists()


def test_a_failure_after_money_was_spent_says_what_was_spent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def breaks(**kwargs: Any) -> None:
        kwargs["out"].write_text("{}\n")
        lanes_live.Ledger(kwargs["out"]).sent(2.5)
        raise ValueError("zz not for printing")

    monkeypatch.setattr(lanes_live, "execute", breaks)
    monkeypatch.setattr(lanes_live, "_scratch_from", lambda folder: None)
    assert run.main(argv(tmp_path, "--recorded"), env={}) == 1
    said = capsys.readouterr()
    assert "cannot run" not in said.err and "spent_pounds=2.00" in said.err and "zz" not in said.err


# --- partial runs -------------------------------------------------------------------------------------


def state_and_truth() -> tuple[dict[str, Any], dict[str, Any]]:
    fact = {"page": 1, "kind": "result", "value": "made up", "quote": "made up", "fields": {}}
    state = {
        "pages": {"1": {"words": [], "source_type": "x"}, "2": {"words": [], "source_type": None, "failed": True}},
        "facts": [{**fact, "word_ids": ["p1w1"], "lane": "lane1"}],
        "read": [1],
    }
    return state, {"facts": [fact, {**fact, "page": 2}], "pages": []}


def test_a_stopped_run_is_scored_only_on_the_pages_it_read() -> None:
    state, truth = state_and_truth()
    found = {f["name"]: f for f in lanes_report.figures(state, [], truth)}
    assert (found["recall.blended"]["part"], found["recall.blended"]["whole"]) == (1, 1)
    assert (found["pages_read"]["part"], found["pages_read"]["whole"]) == (1, 2)
    assert found["pages_failed"]["part"] == 0


def test_a_partial_report_says_so_at_the_top() -> None:
    shown = lanes_report.render([lanes_report.figure("recall", 9, 10)], partial="3 requests had no saved answer")
    assert shown.splitlines()[0] == "PARTIAL: 3 requests had no saved answer"


def test_pages_are_sent_in_a_fixed_shuffled_order() -> None:
    pages = list(range(1, 101))
    sent = lanes_live.send_order(pages)
    assert sent != pages and sorted(sent) == pages and sent == lanes_live.send_order(pages)


# --- router recall ------------------------------------------------------------------------------------


def lane(number: int, groups: list[str], added: int = 0) -> dict[str, Any]:
    return {
        "lane": number, "action": "accept", "reasons": [], "groups": groups, "facts": added, "added": added,
        "regions_raised": 0, "regions_open": 0, "sweep_recovered": 0, "sweep_answer_ids": [], "flagged": [],
    }  # fmt: skip


def routed(sampled: int, *, caught: int = 4, risk_only: int = 5) -> dict[str, Any]:
    chains = [[lane(1, ["check_failure"]), lane(2, [], 1)] for _ in range(caught)]
    chains += [[lane(1, ["risk"]), lane(2, [], 1)] for _ in range(risk_only)]
    chains += [[lane(1, ["qa"]), lane(2, [], int(n == 0))] for n in range(sampled)]
    reports = [{"page": n, "failed": False, "lane_reached": 1, "lanes": c} for n, c in enumerate(chains, 1)]
    return {"pages": {str(r["page"]): {"words": []} for r in reports}, "reports": reports}


def recall_of(state: dict[str, Any]) -> dict[str, Any]:
    figures = lanes_report.figures(state, [], {"pages": [], "facts": []})
    return next(f for f in figures if f["name"] == "router.recall_from_blind_sample")


def test_only_check_and_sweep_escalations_are_the_routers_catches() -> None:
    sampled = lanes_report.MIN_SAMPLE
    found = recall_of(routed(sampled))
    not_caught = sampled + 5
    assert found["part"] == 4 and found["whole"] == pytest.approx(4 + not_caught / sampled)


def test_router_recall_under_the_minimum_sample_is_not_measured() -> None:
    assert lanes_report.MIN_SAMPLE >= 30
    assert recall_of(routed(lanes_report.MIN_SAMPLE - 1))["value"] is None


def test_the_run_samples_more_and_says_what_the_sample_costs() -> None:
    assert float(lanes_live.run_env({})["LANE_QA_SAMPLE_RATE"]) >= 0.1
    assert lanes_live.run_env({"LANE_QA_SAMPLE_RATE": "0.5"})["LANE_QA_SAMPLE_RATE"] == "0.5"
    usage = {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0}
    calls = [{"lane": "lane2", "task": "T-07b", "usage": usage, "pounds": 1.0, "seconds": 1.0}] * 2
    found = {f["name"]: f for f in lanes_report.figures(routed(3, caught=0, risk_only=1), calls, {"facts": []})}
    assert found["cost_pounds.blind_sample"]["part"] == pytest.approx(2.0 * 3 / 4)


# --- spending -----------------------------------------------------------------------------------------


def test_the_case_cost_guard_cannot_pause_a_run_inside_the_money_limit() -> None:
    limit_usd = 20 * lanes_live.USD_PER_GBP
    guard = ai_settings(lanes_live.run_env({}, limit_usd=limit_usd, pages=900)).cost_guard
    cheapest = min(into for into, _ in lanes_live.PRICES.values()) * lanes_live.CACHE_READ / 1e6
    assert guard.allowance(900) > limit_usd / cheapest and guard.allowance(0) > limit_usd / cheapest


async def test_the_first_request_of_each_model_task_and_schema_goes_alone(tmp_path: Path) -> None:
    inner = Slow()
    inner.release.clear()
    capped = client(tmp_path, inner, 100)
    sent = [request(n, task=task) for n in range(3) for task in ("T-07b", "T-07s")]
    first = asyncio.gather(*(capped.invoke(r) for r in sent))
    await inner.first_sent.wait()
    for _ in range(20):
        await asyncio.sleep(0)
    assert sorted(r.task_id or "" for r in inner.sent) == ["T-07b", "T-07s"]
    inner.release.set()
    await first


# --- the paid path, against a mocked transport --------------------------------------------------------


def live(handler: Any) -> LiveAnthropic:
    settings = ai_settings(lanes_live.run_env({}))
    return LiveAnthropic(settings, KEY, transport=httpx2.MockTransport(handler))


def message(model: str = SONNET, output: int = 200) -> dict[str, Any]:
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model,
        "content": [{"type": "tool_use", "id": "t1", "name": "record_output", "input": {"pages": []}}],
        "stop_reason": "tool_use", "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": output, "cache_read_input_tokens": 700,
                  "cache_creation_input_tokens": 90},
    }  # fmt: skip


def streamed(output: int = 200, **more: Any) -> httpx2.Response:
    events = sse_events(message(output=output), **more)
    return httpx2.Response(200, content=events, headers={"content-type": "text/event-stream"})


def strict_request(n: int) -> ModelRequest:
    schema = {"type": "object", "additionalProperties": False, "properties": {}, "required": []}
    return ModelRequest(
        model_id=SONNET, system="s", context={}, text=f"zz{n}", schema=schema, max_tokens=1000, task_id="T-07b"
    )


async def test_a_paid_answer_is_charged_its_reported_tokens_cache_included(tmp_path: Path) -> None:
    capped = client(tmp_path, live(lambda _: streamed()), 100)
    await capped.invoke(strict_request(1))
    usage = lanes_live.Usage(input=100, output=200, cache_write=90, cache_read=700)
    assert capped.meter.spent == pytest.approx(lanes_live.cost_usd(SONNET, usage))
    assert lines(tmp_path / "run.jsonl")[-1]["usage"]["cache_read"] == 700


async def test_a_refused_first_paid_call_stops_the_run_with_one_request(tmp_path: Path) -> None:
    seen: list[int] = []

    def refuse(_: httpx2.Request) -> httpx2.Response:
        seen.append(1)
        return httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error"}})

    capped = client(tmp_path, live(refuse), 100)
    with pytest.raises(ProcessingPaused):
        await capped.invoke(strict_request(1))
    assert len(seen) == 1 and capped.meter.spent == 0 and capped.meter.stopped == "first_call_refused"


def refusing_strict(seen: list[bool]) -> Any:
    """The API as it treats a schema over strict mode's limits: a 400, then an answer to the plain request."""

    def handle(sent: httpx2.Request) -> httpx2.Response:
        strict = bool(json.loads(sent.content)["tools"][0].get("strict"))
        seen.append(strict)
        if strict:
            return httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error"}})
        return streamed()

    return handle


async def test_the_old_pipelines_first_call_may_be_sent_again_without_strict(tmp_path: Path) -> None:
    seen: list[bool] = []
    saver = lanes_live.Saver(tmp_path / "run.jsonl")
    inner = live(refusing_strict(seen))
    capped = lanes_live.MeteredClient(inner, lanes_live.Meter(100), saver, plain_resend=True)
    await capped.invoke(strict_request(1))
    await capped.invoke(strict_request(2))
    assert seen == [True, False, False]  # refused once, then remembered
    usage = lanes_live.Usage(input=100, output=200, cache_write=90, cache_read=700)
    assert capped.meter.stopped is None
    assert capped.meter.spent == pytest.approx(2 * lanes_live.cost_usd(SONNET, usage))


async def test_the_old_pipeline_still_stops_when_the_plain_request_is_refused_too(tmp_path: Path) -> None:
    seen: list[int] = []

    def refuse(_: httpx2.Request) -> httpx2.Response:
        seen.append(1)
        return httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error"}})

    saver = lanes_live.Saver(tmp_path / "run.jsonl")
    capped = lanes_live.MeteredClient(live(refuse), lanes_live.Meter(100), saver, plain_resend=True)
    with pytest.raises(ProcessingPaused):
        await capped.invoke(strict_request(1))
    assert len(seen) == 2 and capped.meter.spent == 0 and capped.meter.stopped == "first_call_refused"


async def test_a_broken_stream_with_no_usage_is_charged_its_reservation(tmp_path: Path) -> None:
    broken = {"type": "overloaded_error", "message": "zz"}
    capped = client(tmp_path, live(lambda _: streamed(fail_with=broken)), 100)
    with pytest.raises(Exception):  # noqa: B017, PT011
        await capped.invoke(strict_request(1))
    assert capped.meter.spent == pytest.approx(lanes_live.worst_cost_usd(strict_request(1)))


async def test_the_limit_reached_with_paid_calls_open_lets_them_finish(tmp_path: Path) -> None:
    release = asyncio.Event()

    async def answer(_: httpx2.Request) -> httpx2.Response:
        await release.wait()
        return streamed(output=1000)

    one = lanes_live.worst_cost_usd(strict_request(0))
    capped = client(tmp_path, live(answer), one * 3.5)
    await asyncio.wait_for(_prove(capped, release), 10)
    release.clear()
    calls = asyncio.gather(*(capped.invoke(strict_request(n)) for n in range(1, 12)), return_exceptions=True)
    for _ in range(200):
        await asyncio.sleep(0)
    release.set()
    done = await asyncio.wait_for(calls, 10)
    assert any(isinstance(d, ProcessingPaused) for d in done)
    assert capped.meter.peak <= one * 3.5 + 1e-12 and capped.meter.spent <= one * 3.5
    assert capped.meter.stopped == "money_limit"


async def _prove(capped: lanes_live.MeteredClient, release: asyncio.Event) -> None:
    release.set()
    await capped.invoke(strict_request(0))


# --- a lane's value is all its fields' words ----------------------------------------------------------


def test_a_fact_that_also_cites_its_date_is_found_by_its_field_and_the_strict_count_is_shown_too() -> None:
    wanted = {"page": 1, "kind": "consultation", "value": "zz review next week", "quote": "zz review next week"}
    found = {
        "page": 1, "kind": "consultation", "value": "3 March 2019 zz review next week", "word_ids": ["p1w1"],
        "fields": {"date": "3 March 2019", "history": "zz review next week"}, "lane": "lane1",
    }  # fmt: skip
    state = {"pages": {"1": {"words": []}}, "facts": [found]}
    figures = {f["name"]: f for f in lanes_report.figures(state, [], {"facts": [{**wanted, "fields": {}}]})}
    assert (figures["recall.blended"]["part"], figures["precision.blended"]["part"]) == (1, 1)
    assert (figures["recall.blended.whole_value"]["part"], figures["recall.blended.whole_value"]["whole"]) == (0, 1)


async def test_the_recorded_estimate_counts_everything_that_would_be_sent(tmp_path: Path) -> None:
    (tmp_path / "answer").mkdir()
    stand_in = lanes_live.CommittedClient(Source(pages={}, recordings=tmp_path, case={}), [1])
    bare = ModelRequest(
        model_id=HAIKU, system="", context={}, text="=== PAGE 1 ===\n> p1w1 zz", schema={}, task_id="T-07b"
    )
    full = ModelRequest(
        model_id=HAIKU, system="s" * 4000, context={"c": "c" * 4000}, text=bare.text, schema={"d": "d" * 4000},
        task_id="T-07b",
    )  # fmt: skip
    extra = (await stand_in.invoke(full)).input_tokens - (await stand_in.invoke(bare)).input_tokens
    assert extra >= 3000
