"""Third-round findings on the one paid run (P1h fixes 3). Every model here is a stand-in; all words are made up."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core.ai.bedrock import ModelRequestRefused
from app.evals import lanes_live, lanes_report, live_score
from tests.unit.test_foundation_eval_lanes_fixes import Pages, pages_request
from tests.unit.test_foundation_eval_lanes_live import HAIKU, SONNET, Slow, client, lines, request
from tests.unit.test_foundation_eval_lanes_second import AMLODIPINE, MCV, gold, got

pytestmark = pytest.mark.anyio


def paid(tmp_path: Path, name: str, inner: Any, carried: float = 0.0, saved: str | None = None) -> Any:
    resume = lanes_live.Saved(tmp_path / saved, resume=True) if saved else None
    return lanes_live.MeteredClient(
        inner,
        lanes_live.Meter(100, spent=carried),
        lanes_live.Saver(tmp_path / name),
        lanes_live.Ledger(tmp_path / name, carried),
        resume=resume,
    )


def charged(capped: Any) -> float:
    return float(sum(x["pounds"] for x in [*capped.records, *capped.failed]))


# --- 1: a resume that stops at once loses nothing -------------------------------------------------------


async def test_a_resume_that_stops_at_once_has_every_answer_and_charge(tmp_path: Path) -> None:
    first = paid(tmp_path, "a.jsonl", Pages())
    await first.invoke(pages_request(1, 2))
    await first.invoke(pages_request(3))
    spent = first.meter.spent

    paid(tmp_path, "b.jsonl", Pages(), lanes_live.spent_usd(tmp_path / "a.jsonl"), "a.jsonl")  # asks nothing
    assert lanes_live.spent_usd(tmp_path / "b.jsonl") == pytest.approx(spent)

    inner = Pages()
    third = paid(tmp_path, "c.jsonl", inner, lanes_live.spent_usd(tmp_path / "b.jsonl"), "b.jsonl")
    for sent in (pages_request(1), pages_request(2, 3)):
        await third.invoke(sent)
    assert inner.sent == [] and third.meter.spent == pytest.approx(spent)
    assert charged(third) == pytest.approx(charged(first)), "each charge once, served or not"
    assert len([x for x in lines(tmp_path / "c.jsonl") if x["type"] == "answer"]) == 2


# --- 4: a model's own refusal is charged once -----------------------------------------------------------


async def test_a_models_refusal_is_charged_once_on_resume_and_replay(tmp_path: Path) -> None:
    inner = Slow()
    first = paid(tmp_path, "a.jsonl", inner)
    await first.invoke(request(0))
    inner.fail = ModelRequestRefused("refusal").annotated(error_code="refusal")
    await first.invoke(request(1))

    again = Slow()
    second = paid(tmp_path, "b.jsonl", again, lanes_live.spent_usd(tmp_path / "a.jsonl"), "a.jsonl")
    for n in range(2):
        await second.invoke(request(n))
    assert again.sent == [] and charged(second) == pytest.approx(charged(first))

    replayed = client(tmp_path, lanes_live.ReplayClient(tmp_path / "a.jsonl"), 100)
    for n in range(2):
        await replayed.invoke(request(n))
    earlier = lanes_live.replay_charges(tmp_path / "a.jsonl")
    assert charged(replayed) + sum(x["pounds"] for x in earlier) == pytest.approx(charged(first))


def test_a_partial_run_divides_the_spend_by_the_pages_it_was_for() -> None:
    usage = {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0}
    calls = [{"lane": "lane2", "task": "T-07b", "usage": usage, "pounds": 1.0, "seconds": 1.0}]
    state: dict[str, Any] = {
        "pages": {str(n): {"words": []} for n in (1, 2, 3, 4)},
        "read": [1],
        "paid_for": [1, 2, 3],
        "not_finished": [3],
    }
    found = {f["name"]: f for f in lanes_report.figures(state, calls, {"facts": []})}
    assert found["cost_per_1000_pages"]["whole"] == 3
    assert found["sonnet_cost_per_1000_pages"]["whole"] == 2
    assert (found["pages_not_finished"]["part"], found["pages_not_finished"]["whole"]) == (1, 4)


# --- 3: never asked, judged per lane --------------------------------------------------------------------


async def test_a_page_whose_second_lane_question_was_never_sent_is_not_finished(tmp_path: Path) -> None:
    capped = client(tmp_path, Slow(), 100)
    for n in (1, 2):
        await capped.invoke(request(n, HAIKU))
    await capped.invoke(request(2, SONNET))
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    for n in (1, 2, 3):
        await replay.invoke(request(n, HAIKU))
    for n in (1, 2, 4):
        await replay.invoke(request(n, SONNET))
    assert replay.never_asked() == {3}
    assert replay.not_finished() == {1, 4}


# --- 2: the matcher does not flatter --------------------------------------------------------------------


def matched(found: dict[str, Any], wanted: dict[str, Any], **how: Any) -> bool:
    return bool(live_score.match_facts([found], [wanted], by_field=True, **how)[0])


def whole(said: str, **fields: Any) -> dict[str, Any]:
    return {**got(**fields), "value": said}


@pytest.mark.parametrize(
    ("found", "wanted"),
    [
        (got("prescription", drug="Amlodipine 5mg", dose="10mg"), AMLODIPINE),
        (got("prescription", drug="Amlodipine 5mg", dose="Take 10mg daily"), AMLODIPINE),
        (whole("87 fL", value="87", unit="fL"), MCV),  # the whole value, no test name
        (got(value="87", unit="fL"), MCV),
        (whole("Amlodipine 5mg tablets", dose="5mg"), AMLODIPINE),  # no drug name
        (got("prescription", drug="tablets", dose="5mg"), AMLODIPINE),
    ],
)
def test_a_contradiction_or_a_missing_name_is_only_a_lenient_match(
    found: dict[str, Any], wanted: dict[str, Any]
) -> None:
    assert not matched(found, wanted)


def test_both_the_strict_and_the_lenient_figures_are_shown() -> None:
    wanted = gold("87 fL", "MCV 87 fL", test="MCV")
    found = {**whole("87 fL", value="87", unit="fL"), "word_ids": ["p1w1"], "lane": "lane1"}
    assert matched(found, wanted, strict=False)
    state = {"pages": {"1": {"words": []}}, "facts": [found]}
    figures = {f["name"]: f for f in lanes_report.figures(state, [], {"facts": [wanted]})}
    assert (figures["recall.blended"]["part"], figures["precision.blended"]["part"]) == (0, 0)
    assert figures["recall.blended.lenient"]["part"] == figures["precision.blended.lenient"]["part"] == 1
    assert figures["recall.kind.result.lenient"]["part"] == 1
    assert "lenient" in lanes_report.render([figures["recall.blended.lenient"]])
