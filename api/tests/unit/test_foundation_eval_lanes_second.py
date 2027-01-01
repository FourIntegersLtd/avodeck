"""Second-round findings on the one paid run (P1h fixes 2). Every model here is a stand-in; all words are made up."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core.ai.bedrock import ModelRequestRefused, ModelUnavailable
from app.core.errors import ProcessingPaused
from app.evals import lanes_live, lanes_report, live_score
from app.evals.extraction_live import Source
from tests.unit.test_foundation_eval_lanes_live import SONNET, Slow, argv, client, lines, request

pytestmark = pytest.mark.anyio


# --- 1: fields split as the schema asks ----------------------------------------------------------------


def gold(value: str, quote: str, kind: str = "result", **fields: Any) -> dict[str, Any]:
    return {"page": 1, "kind": kind, "value": value, "quote": quote, "fields": fields, "event_date": "2019-03-03"}


def got(kind: str = "result", **fields: Any) -> dict[str, Any]:
    value = " ".join(str(v) for v in fields.values() if isinstance(v, str))
    return {"page": 1, "kind": kind, "value": value, "fields": fields}


def matched(found: dict[str, Any], wanted: dict[str, Any]) -> bool:
    return bool(live_score.match_facts([found], [wanted], by_field=True)[0])


MCV = gold("87 fL", "MCV 87 fL", test="MCV", flag="")
AMLODIPINE = gold("Amlodipine 5mg tablets", "Amlodipine 5mg tablets", "prescription", quantity="28 tablet")


@pytest.mark.parametrize(
    ("found", "wanted"),
    [
        (got(test="MCV", value="87", unit="fL", date="3 Mar 2019"), MCV),
        (got(test="MCV", value="87", unit="fL", reference_range="80 - 100", flag="H"), MCV),
        (got("prescription", drug="Amlodipine", dose="5mg", repeat=True), AMLODIPINE),
        (got("prescription", drug="Amlodipine 5mg", dose="One each morning", quantity="28 tablet"), AMLODIPINE),
        (got("prescription", drug="Amlodipine 5mg tablets", dose="One each morning"), AMLODIPINE),
    ],
)
def test_a_right_answer_in_split_fields_is_the_expected_fact(found: dict[str, Any], wanted: dict[str, Any]) -> None:
    assert matched(found, wanted)


@pytest.mark.parametrize(
    ("found", "wanted"),
    [
        (got(test="ALT", value="87", unit="fL"), MCV),  # the wrong test name
        (got(test="MCV", value="87", unit="pg"), MCV),  # a different unit
        (got(test="MCV", value="29", unit="fL"), MCV),  # the next row's figure
        (got(test="MCV", value="29", unit="fL", reference_range="87"), MCV),
        (got(test="MCV", value="87"), MCV),  # the unit left out
        (got("prescription", drug="Amlodipine", dose="10mg"), AMLODIPINE),
        (got("prescription", drug="Amlodipine", dose="5microgram"), AMLODIPINE),
        (got("prescription", drug="Ramipril", dose="5mg"), AMLODIPINE),
        (got("prescription", drug="Amlodipine"), AMLODIPINE),
    ],
)
def test_a_wrong_answer_in_split_fields_is_not(found: dict[str, Any], wanted: dict[str, Any]) -> None:
    assert not matched(found, wanted)


def test_the_printed_words_alone_are_enough_when_the_value_says_more_than_the_page() -> None:
    wanted = gold("Zz attendance: Zz injury", "Zz injury", "letter")
    assert matched(got("letter", specialty="Zz injury", date="3 Mar 2019"), wanted)
    assert not matched(got("letter", specialty="Zz"), wanted)


def test_a_percentage_carries_its_own_unit_so_the_form_after_it_may_be_left() -> None:
    wanted = gold("Zzdrug 1% cream", "Zzdrug 1% cream", "prescription")
    assert matched(got("prescription", drug="Zzdrug", dose="1%"), wanted)
    assert not matched(got("prescription", drug="Zzdrug", dose="2%"), wanted)


def test_the_kind_and_page_must_still_agree() -> None:
    found = got(test="MCV", value="87", unit="fL")
    assert not matched({**found, "page": 2}, MCV) and not matched({**found, "kind": "examination"}, MCV)


async def test_the_recorded_answer_splits_a_result_and_a_medicine(tmp_path: Path) -> None:
    (tmp_path / "answer").mkdir()
    facts = [
        {"kind": "result", "value": "87 fL", "word_ids": ["p1w2", "p1w3"], "fields": {"test": "MCV"}},
        {"kind": "prescription", "value": "Zzdrug 5mg tablets", "word_ids": ["p1w4", "p1w5", "p1w6"], "fields": {}},
    ]
    recorded = {"response": {"responses": [{"output": {"facts": facts}}]}}
    (tmp_path / "answer" / "t07b-records-p0001.json").write_text(json.dumps(recorded))
    stand_in = lanes_live.CommittedClient(Source(pages={}, recordings=tmp_path, case={}), [1])
    block = "> p1w1 MCV\np1w2 87\np1w3 fL\n> p1w4 Zzdrug\np1w5 5mg\np1w6 tablets"
    page = stand_in.page(1, block)
    said = [{f["name"]: f["word_ids"] for f in fact["fields"]} for fact in page["facts"]]
    assert (said[0]["test"], said[0]["value"], said[0]["unit"]) == (["p1w1"], ["p1w2"], ["p1w3"])
    assert (said[1]["drug"], said[1]["dose"]) == (["p1w4"], ["p1w5"]) and len(said[1]) == 2


# --- 2: credit running out must not look like refused pages ---------------------------------------------


def refusal() -> ModelRequestRefused:
    return ModelRequestRefused("invalid_request_error").annotated(status=400, error_type="invalid_request_error")


async def test_five_request_refusals_in_a_row_stop_the_run(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    await capped.invoke(request(0))
    inner.fail = refusal()
    for n in range(1, 5):
        assert (await capped.invoke(request(n))).output == {}
    assert capped.meter.stopped is None
    with pytest.raises(ProcessingPaused):
        await capped.invoke(request(5))
    assert capped.meter.stopped == "request_refusals"
    failed = [x for x in lines(tmp_path / "run.jsonl") if x["type"] == "failed"]
    assert failed[-1]["status"] == 400 and failed[-1]["error_type"] == "invalid_request_error"
    assert not any(x["refused"] for x in failed), "a request refusal is not a saved answer"


async def test_refusals_past_two_percent_stop_the_run_once_a_hundred_are_sent(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 1000)
    with pytest.raises(ProcessingPaused):
        for n in range(200):
            inner.fail = refusal() if n % 20 == 10 else None
            await capped.invoke(request(n))
    assert len(inner.sent) == 111, "the first refusal past 2% once 100 were sent"
    assert capped.meter.stopped == "request_refusals"


async def test_resume_asks_a_refused_request_again_but_not_a_models_refusal(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    await capped.invoke(request(0))
    inner.fail = refusal()
    await capped.invoke(request(1))
    inner.fail = ModelRequestRefused("refusal").annotated(error_code="refusal")
    await capped.invoke(request(2))
    again = Slow()
    resumed = lanes_live.MeteredClient(
        again, lanes_live.Meter(100), lanes_live.Saver(tmp_path / "next.jsonl"),
        resume=lanes_live.Saved(tmp_path / "run.jsonl", resume=True),
    )  # fmt: skip
    for n in range(3):
        await resumed.invoke(request(n))
    assert [r.text for r in again.sent] == [request(1).text]


# --- 9: only a configuration error stops the run on a first request ------------------------------------


async def test_a_models_refusal_on_the_first_request_does_not_stop_the_run(tmp_path: Path) -> None:
    inner = Slow(fail=ModelRequestRefused("refusal").annotated(error_code="refusal"))
    capped = client(tmp_path, inner, 100)
    assert (await capped.invoke(request(1))).output == {}
    inner.fail = None
    await capped.invoke(request(2))
    assert capped.meter.stopped is None and len(inner.sent) == 2


async def test_a_bad_key_on_the_first_request_stops_the_run(tmp_path: Path) -> None:
    inner = Slow(fail=ModelUnavailable("authentication_error").annotated(status=401))
    capped = client(tmp_path, inner, 100)
    with pytest.raises(ProcessingPaused):
        await capped.invoke(request(1))
    assert capped.meter.stopped == "first_call_refused"


# --- 4: a page never asked is not a miss ----------------------------------------------------------------


async def test_a_replay_names_the_pages_the_saved_run_never_asked(tmp_path: Path) -> None:
    capped = client(tmp_path, Slow(), 100)
    await capped.invoke(request(1))
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    await replay.invoke(request(1))
    await replay.invoke(request(2))
    assert replay.never_asked() == {2}


# --- 5: one matcher for router observability ------------------------------------------------------------


def test_a_fact_matched_by_its_fields_is_not_counted_as_a_router_miss() -> None:
    wanted = gold("87 fL", "MCV 87 fL", test="MCV")
    found = {**got(test="MCV", value="87", unit="fL"), "word_ids": ["p1w1", "p1w2", "p1w3"], "lane": "lane1"}
    words = [{"id": f"p1w{n}", "text": t, "conf": 1.0} for n, t in enumerate(["MCV", "87", "fL"], 1)]
    state = {"pages": {"1": {"words": words}}, "facts": [found]}
    figures = {f["name"]: f for f in lanes_report.figures(state, [], {"facts": [wanted]})}
    assert figures["router.observability"]["whole"] == 0


# --- 6: every charge is in the cost ---------------------------------------------------------------------


def test_a_charged_call_that_failed_is_in_the_cost_and_on_its_own_line() -> None:
    usage = {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0}
    calls = [{"lane": "lane2", "task": "T-07b", "usage": usage, "pounds": 1.0, "seconds": 1.0}]
    failed = [{"lane": "lane2", "pounds": 0.5}]
    state: dict[str, Any] = {"pages": {"1": {"words": []}}}
    found = {f["name"]: f for f in lanes_report.figures(state, calls, {"facts": []}, failed=failed)}
    assert found["cost_pounds.retries_and_failed"]["part"] == 0.5
    assert found["cost_per_1000_pages"]["part"] == 1500 and found["sonnet_cost_per_1000_pages"]["part"] == 1500


async def test_a_resumed_run_keeps_the_charges_of_the_failed_calls_before_it(tmp_path: Path) -> None:
    inner = Slow()
    capped = client(tmp_path, inner, 100)
    await capped.invoke(request(1, SONNET))
    inner.fail = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        await capped.invoke(request(2, SONNET))
    carried = lanes_live.failed_charges(tmp_path / "run.jsonl")
    assert len(carried) == 1 and carried[0]["lane"] == "lane2" and carried[0]["pounds"] > 0


# --- 7: a file is resumed once ----------------------------------------------------------------------------


def test_a_saved_run_is_resumed_once_and_the_newer_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = tmp_path / "old.jsonl"
    old.write_text("{}\n")
    lanes_live.ledger_path(old).write_text("{}\n")
    lanes_live.mark_resumed(old, tmp_path / "newer.jsonl")
    with pytest.raises(ValueError, match="newer.jsonl"):
        lanes_live.mark_resumed(old, tmp_path / "third.jsonl")
    from app.evals import run

    code = run.main([*argv(tmp_path, "--recorded", "--resume", str(old))], env={})
    assert code == run.NEEDS_CLOUD and "newer.jsonl" in capsys.readouterr().err


# --- 8: time of a resumed or replayed run -----------------------------------------------------------------


def test_time_to_complete_is_not_measured_without_one_whole_session() -> None:
    found = {f["name"]: f for f in lanes_report.figures({"pages": {"1": {}}, "seconds": None}, [], {"facts": []})}
    assert found["time_to_complete_seconds"]["value"] is None
