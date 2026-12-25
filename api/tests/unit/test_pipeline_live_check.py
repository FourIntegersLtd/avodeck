"""The paid T-07b live check (`app.evals.run --task extraction-live`): the fixed sample, the spend
bounds, the scoring and the compare. No network and no database. Messages name pages and counts only
(rule 6).
"""

from __future__ import annotations

import asyncio
import collections
import json
from typing import Any

import httpx2
import pytest

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.config import ai_settings
from app.core.errors import ProcessingPaused
from app.evals import extraction_live, live_sample, live_score, run
from tests.support.ai import cell_env
from tests.support.live_ai import sse_events
from tests.support.packs import REPO

EXPECTED = REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected"


def rows(name: str) -> Any:
    return json.loads((EXPECTED / name).read_text())


# --- the sample ------------------------------------------------------------------------------------


def test_the_sample_is_the_same_every_time() -> None:
    first = live_sample.select(EXPECTED, 150)
    assert first == live_sample.select(EXPECTED, 150)
    assert len(first.pages) == 150
    assert list(first.pages) == sorted(set(first.pages))


def test_the_sample_covers_every_page_style_and_planted_item() -> None:
    sample = set(live_sample.select(EXPECTED, 150).pages)
    types = {int(r["page"]): r["document_type"] for r in rows("sources.json")}
    styles = {(p["group"], types[int(p["page"])], p["quality"]) for p in rows("pages.json")}
    covered = {(p["group"], types[int(p["page"])], p["quality"]) for p in rows("pages.json") if p["page"] in sample}
    assert styles == covered
    for item, pages in live_sample.planted_pages(EXPECTED).items():
        assert sample & set(pages), f"planted item {item} has no page in the sample"


def test_a_sample_too_small_to_cover_everything_is_refused() -> None:
    with pytest.raises(ValueError):
        live_sample.select(EXPECTED, 20)


def test_the_sample_counts_its_pages_per_style() -> None:
    sample = live_sample.select(EXPECTED, 150)
    assert sum(sample.styles.values()) == 150


# --- spend bounds ----------------------------------------------------------------------------------


class FakeClient:
    endpoint = "https://api.anthropic.com"

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        await asyncio.sleep(0.01)
        return ModelResponse(output={"pages": []}, input_tokens=10, output_tokens=5)


def request(task_id: str = "T-07b", page: int = 1) -> ModelRequest:
    return ModelRequest(
        model_id="m",
        system="s",
        context={},
        text=f"=== PAGE {page} ===\nw1 word",
        schema={"type": "object"},
        task_id=task_id,
    )


def test_no_call_is_sent_past_the_cap_and_calls_in_flight_finish() -> None:
    inner = FakeClient()
    capped = extraction_live.CappedClient(inner, max_calls=2)

    async def go() -> list[Any]:
        return await asyncio.gather(*(capped.invoke(request(page=n)) for n in range(1, 6)), return_exceptions=True)

    results = asyncio.run(go())
    assert len(inner.requests) == 2
    assert [isinstance(r, ProcessingPaused) for r in results].count(True) == 3
    assert capped.capped is True
    assert [c.pages for c in capped.calls] == [(1,), (2,)]


def test_other_tasks_are_never_sent() -> None:
    inner = FakeClient()
    capped = extraction_live.CappedClient(inner, max_calls=1)
    asyncio.run(capped.invoke(request(task_id="T-07c")))
    assert inner.requests == []
    assert capped.calls == []
    assert capped.capped is False


def refusing_strict(sent: list[bool]) -> LiveAnthropic:
    """The real client over a stand-in model that answers 400 to a strict request: it then resends it plain,
    inside the one call. `sent` gets whether each request that reached the model was strict."""
    reply = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "stand-in",
        "content": [{"type": "tool_use", "id": "t1", "name": "record_output", "input": {"pages": []}}],
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }

    def handle(req: httpx2.Request) -> httpx2.Response:
        strict = b'"strict":true' in req.content.replace(b" ", b"")
        sent.append(strict)
        if strict:
            error = {"type": "invalid_request_error", "message": "refused"}
            return httpx2.Response(400, json={"type": "error", "error": error})
        return httpx2.Response(200, content=sse_events(reply), headers={"content-type": "text/event-stream"})

    settings = ai_settings(cell_env(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="test-key"))
    return LiveAnthropic(settings, "test-key", transport=httpx2.MockTransport(handle))


def live_request(capped: extraction_live.CappedClient, page: int = 1) -> ModelRequest:
    model = next(iter(capped.inner.settings.direct_models.values()))  # type: ignore[attr-defined]
    return ModelRequest(
        model_id=model,
        system="s",
        context={},
        text=f"=== PAGE {page} ===\nw1 word",
        schema={"type": "object", "properties": {"pages": {"type": "array", "items": {"type": "string"}}}},
        max_tokens=64,
        task_id="T-07b",
    )


def test_a_resend_without_strict_counts_towards_the_cap() -> None:
    sent: list[bool] = []
    capped = extraction_live.CappedClient(refusing_strict(sent), max_calls=3)

    async def go() -> None:
        await capped.invoke(live_request(capped, 1))  # refused strict, then plain: two requests
        await capped.invoke(live_request(capped, 2))  # remembered: plain at once
        with pytest.raises(ProcessingPaused):
            await capped.invoke(live_request(capped, 3))

    asyncio.run(go())
    assert sent == [True, False, False]
    assert capped.sent == 3
    assert capped.capped is True


def test_a_resend_past_the_cap_is_not_sent() -> None:
    sent: list[bool] = []
    capped = extraction_live.CappedClient(refusing_strict(sent), max_calls=1)

    with pytest.raises(ProcessingPaused):
        asyncio.run(capped.invoke(live_request(capped)))

    assert sent == [True]
    assert capped.sent == 1
    assert capped.capped is True


@pytest.mark.parametrize(
    "arguments",
    [
        ["--arm", "on", "--max-calls", "5"],
        ["--arm", "off", "--first-call-only"],
    ],
)
def test_nothing_runs_without_confirm_paid(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    code = run.main(["--task", "extraction-live", *arguments], env=cell_env())
    assert code == run.NEEDS_CLOUD
    assert "--confirm-paid" in capsys.readouterr().err


def test_a_run_needs_a_call_cap(capsys: pytest.CaptureFixture[str]) -> None:
    code = run.main(["--task", "extraction-live", "--arm", "on", "--confirm-paid"], env=cell_env())
    assert code == run.NEEDS_CLOUD
    assert "--max-calls" in capsys.readouterr().err


@pytest.mark.parametrize("cap", ["0", "-1"])
@pytest.mark.parametrize("mode", [[], ["--first-call-only"]])
def test_a_call_cap_below_one_is_refused(cap: str, mode: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    # No --confirm-paid: the value is refused as the arguments are read, before anything could run.
    with pytest.raises(SystemExit) as stop:
        run.main(["--task", "extraction-live", "--arm", "on", "--max-calls", cap, *mode], env=cell_env())
    assert stop.value.code == run.NEEDS_CLOUD
    assert "--max-calls must be 1 or more" in capsys.readouterr().err


def test_a_database_other_than_the_scratch_one_is_refused() -> None:
    with pytest.raises(ValueError):
        extraction_live.check_scratch_dsn("postgresql://postgres:postgres@127.0.0.1:55322/postgres")
    extraction_live.check_scratch_dsn("postgresql://postgres:postgres@127.0.0.1:57322/postgres")


# --- scoring ---------------------------------------------------------------------------------------


def truth(page: int, kind: str, value: str, date: str | None = None, **fields: str) -> dict[str, Any]:
    return {"page": page, "kind": kind, "value": value, "quote": value, "event_date": date, "fields": fields}


def found(page: int, kind: str, value: str, date: str | None = None, basis: str | None = None, **fields: Any) -> Any:
    return {"page": page, "kind": kind, "value": value, "event_date": date, "date_basis": basis, "fields": fields}


def test_facts_are_counted_by_kind_field_and_date_basis() -> None:
    metrics = live_score.fact_metrics(
        found=[
            found(1, "result", "Hb 120", "2024-01-02", "printed", flag="low", test="Hb"),
            found(1, "result", "Na 1", None, None),
            found(2, "prescription", "Amoxicillin", "2024-01-02", "inferred", repeat=True),
        ],
        truth=[
            truth(1, "result", "Hb 120", "2024-01-02", flag="high", test="Hb"),
            truth(1, "result", "K 4", "2024-01-02"),
            truth(2, "prescription", "Amoxicillin", "2024-03-03", issue_type="Repeat"),
        ],
    )
    assert metrics["by_kind"]["result"] == {"matched": 1, "missed": 1, "extra": 1}
    assert metrics["fields"]["test"] == {"matched": 1, "missed": 0, "extra": 0}
    assert metrics["fields"]["flag"] == {"matched": 0, "missed": 1, "extra": 0}
    assert metrics["dates"]["printed"] == {"right": 1, "compared": 1}
    assert metrics["dates"]["inferred"] == {"right": 0, "compared": 1}
    assert metrics["repeat"] == {"right": 1, "compared": 1}


def test_values_that_only_say_nothing_are_counted_by_field() -> None:
    answers = [
        {
            "facts": [
                {"value": "N/A", "word_ids": ["w1"], "fields": {"dose": "unknown", "drug": "Amoxicillin"}},
                {"value": "-", "word_ids": ["w1"], "fields": {"dose": "None"}},
            ]
        }
    ]
    assert live_score.null_like(answers) == {"value": 2, "dose": 2}


def result_with(**accuracy: float) -> dict[str, Any]:
    return {"partial": False, "sample": {"pages": [1, 2]}, "accuracy": accuracy}


def test_compare_passes_when_every_metric_is_equal_or_higher() -> None:
    table, passed = live_score.compare(result_with(recall=0.9, precision=0.8), result_with(recall=0.9, precision=0.85))
    assert passed is True
    assert [row[0] for row in table] == ["precision", "recall"]


@pytest.mark.parametrize(
    "after",
    [
        {"recall": 0.89, "precision": 0.8},
        {"recall": 0.95},  # a metric that went missing
    ],
)
def test_compare_fails_on_any_lower_or_missing_metric(after: dict[str, float]) -> None:
    _, passed = live_score.compare(result_with(recall=0.9, precision=0.8), result_with(**after))
    assert passed is False


def test_compare_refuses_a_partial_or_different_sample() -> None:
    whole = result_with(recall=0.9)
    assert live_score.compare(whole, {**whole, "partial": True})[1] is False
    assert live_score.compare(whole, {**whole, "sample": {"pages": [1, 3]}})[1] is False


def test_the_compare_command_exits_one_on_a_lower_metric(tmp_path: Any) -> None:
    before, after = tmp_path / "a.json", tmp_path / "b.json"
    before.write_text(json.dumps(result_with(recall=0.9)))
    after.write_text(json.dumps(result_with(recall=0.9)))
    assert run.main(["--compare", str(before), str(after)]) == 0
    after.write_text(json.dumps(result_with(recall=0.5)))
    assert run.main(["--compare", str(before), str(after)]) == 1


def test_compare_refuses_a_result_from_the_first_call_only() -> None:
    # One batch answered is not a whole run, though nothing in it is cut short.
    whole = result_with(recall=0.9)
    first = {**whole, "first_call": {"answered": True, "accepted_strict": True, "fallback_reason": None}}
    assert live_score.compare(first, first)[1] is False
    assert live_score.compare(whole, first)[1] is False
    assert live_score.compare(first, whole)[1] is False


def test_an_out_file_that_cannot_be_written_is_refused_before_anything_is_sent(
    tmp_path: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(**_: Any) -> Any:
        raise AssertionError("the run started")

    monkeypatch.setattr(extraction_live, "execute", never)
    arguments = ["--task", "extraction-live", "--arm", "on", "--max-calls", "5", "--confirm-paid"]
    out = tmp_path / "no-such-folder" / "on.json"
    code = run.main([*arguments, "--out", str(out), "--scratch-dir", str(tmp_path)], env=cell_env())
    assert code == run.NEEDS_CLOUD
    assert "--out" in capsys.readouterr().err


def test_a_run_that_fails_leaves_a_result_marked_partial_and_none_of_what_was_said(tmp_path: Any) -> None:
    out = tmp_path / "on.json"
    out.write_text(json.dumps(result_with(recall=0.9)))  # an earlier whole run kept at the same path

    def fails() -> dict[str, Any]:
        raise RuntimeError("words from a page")

    with pytest.raises(RuntimeError):
        extraction_live.keep(out, fails)
    left = json.loads(out.read_text())
    assert left == {"partial": True, "failed": "RuntimeError"}
    assert live_score.compare(result_with(recall=0.9), left)[1] is False


def test_a_run_that_ends_is_kept_whole(tmp_path: Any) -> None:
    out = tmp_path / "on.json"
    assert extraction_live.keep(out, lambda: result_with(recall=0.9)) == result_with(recall=0.9)
    assert json.loads(out.read_text()) == result_with(recall=0.9)


def test_a_page_asked_again_is_scored_on_the_answer_the_run_kept() -> None:
    # The job keeps a page's first answer unless the later one is better, so the one that stands is the one
    # most like what was stored; the earlier one when they are as like as each other.
    first = extraction_live.Call(
        pages=(1, 2), answer={"pages": [{"page_no": 1, "facts": [1]}, {"page_no": 2, "facts": [1, 2]}]}
    )
    unanswered = extraction_live.Call(pages=(2,))
    again = extraction_live.Call(pages=(2,), answer={"pages": [{"page_no": 2, "facts": []}]})
    calls = [first, unanswered, again]

    def two_were_stored(page: int, answer: Any) -> int:
        return len(answer["facts"])

    def none_was_stored(page: int, answer: Any) -> int:
        return -len(answer["facts"])

    assert extraction_live.standing(calls, [40, 41], two_were_stored) == {
        40: {"page_no": 1, "facts": [1]},
        41: {"page_no": 2, "facts": [1, 2]},
    }
    assert extraction_live.standing(calls, [40, 41], none_was_stored)[41] == {"page_no": 2, "facts": []}
    assert extraction_live.standing(calls, [40, 41], lambda page, answer: 0)[41] == {"page_no": 2, "facts": [1, 2]}


def test_an_answer_for_a_page_its_call_did_not_ask_about_is_not_scored() -> None:
    # The job looks up only the pages a call asked for; a stray answer must not take a real one's place.
    first = extraction_live.Call(pages=(1,), answer={"pages": [{"page_no": 1, "facts": [1]}]})
    stray = extraction_live.Call(
        pages=(2,), answer={"pages": [{"page_no": 2, "facts": []}, {"page_no": 1, "facts": []}, {"page_no": 9}]}
    )
    stands = extraction_live.standing([first, stray], [40, 41], lambda page, answer: -len(answer.get("facts", [])))
    assert stands == {40: {"page_no": 1, "facts": [1]}, 41: {"page_no": 2, "facts": []}}


def test_an_answer_is_as_like_what_was_stored_as_the_facts_it_would_have_kept() -> None:
    words = {"w1": "Sodium", "w2": "140", "w3": "Potassium", "w4": "4.1"}
    stored = collections.Counter({("result", "140"): 1, ("result", "4.1"): 1})
    both = {
        "facts": [
            {"kind": "result", "value": "140", "word_ids": ["w2"]},
            {"kind": "result", "value": "4.1", "word_ids": ["w4"]},
        ]
    }
    one_wrong = {
        "facts": [
            {"kind": "result", "value": "140", "word_ids": ["w2"]},
            {"kind": "result", "value": "9.9", "word_ids": ["w4"]},
        ]
    }
    crossed = {"facts": [{"kind": "result", "value": "140", "word_ids": ["w2"]}]}
    assert extraction_live.likeness(both, words, set(), stored) > extraction_live.likeness(
        one_wrong, words, set(), stored
    )
    assert extraction_live.likeness(crossed, words, {"w2"}, stored) < extraction_live.likeness(
        crossed, words, set(), stored
    )


def test_an_answer_with_a_fact_refused_is_less_like_than_the_same_answer_without_it() -> None:
    # A group asked again after a refusal keeps the later answer, so the one with nothing refused is the one that
    # stands, though both would have kept the same fact.
    words = {"w1": "Sodium", "w2": "140"}
    stored = collections.Counter({("result", "140"): 1})
    first = {
        "facts": [
            {"kind": "result", "value": "140", "word_ids": ["w2"]},
            {"kind": "result", "value": "9.9", "word_ids": ["w1"]},
        ]
    }
    again = {"facts": [{"kind": "result", "value": "140", "word_ids": ["w2"]}]}
    assert extraction_live.likeness(again, words, set(), stored) > extraction_live.likeness(first, words, set(), stored)


def test_an_out_file_that_is_already_there_is_refused_before_anything_is_sent(
    tmp_path: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # An earlier paid result is never written over: not by a new run, and not by a run that fails before it sends.
    def never(**_: Any) -> Any:
        raise AssertionError("the run started")

    monkeypatch.setattr(extraction_live, "execute", never)
    arguments = ["--task", "extraction-live", "--arm", "on", "--max-calls", "5", "--confirm-paid"]
    out = tmp_path / "on.json"
    out.write_text(json.dumps(result_with(recall=0.9)))
    code = run.main([*arguments, "--out", str(out), "--scratch-dir", str(tmp_path)], env=cell_env())
    assert code == run.NEEDS_CLOUD
    assert "--out" in capsys.readouterr().err
    assert json.loads(out.read_text()) == result_with(recall=0.9)


def test_a_marker_that_cannot_be_written_does_not_hide_what_went_wrong(tmp_path: Any) -> None:
    def fails() -> dict[str, Any]:
        raise RuntimeError("words from a page")

    with pytest.raises(RuntimeError):
        extraction_live.keep(tmp_path / "gone" / "on.json", fails)


def test_the_compare_command_says_that_one_call_is_not_a_whole_run(
    tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    first = {
        **result_with(recall=0.9),
        "first_call": {"answered": True, "accepted_strict": True, "fallback_reason": None},
    }
    before, after = tmp_path / "a.json", tmp_path / "b.json"
    before.write_text(json.dumps(first))
    after.write_text(json.dumps(first))
    assert run.main(["--compare", str(before), str(after)]) == 1
    assert "one call" in capsys.readouterr().out
