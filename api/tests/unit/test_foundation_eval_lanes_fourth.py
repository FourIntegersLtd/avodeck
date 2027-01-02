"""Fourth-round findings on the one paid run (P1h fixes 4). Every model here is a stand-in; all words are made up."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core.ai.bedrock import ModelRequest
from app.evals import lanes_live, lanes_report, live_score
from app.evals.extraction_live import Scratch
from tests.unit.test_foundation_eval_lanes_fixes import Pages, pages_request
from tests.unit.test_foundation_eval_lanes_live import HAIKU, client
from tests.unit.test_foundation_eval_lanes_second import AMLODIPINE, MCV, gold, got

pytestmark = pytest.mark.anyio


# --- 2: a file that was not carried whole is not resumed ------------------------------------------------


async def test_a_resume_of_a_half_copied_file_says_to_resume_the_one_before(tmp_path: Path) -> None:
    half = tmp_path / "b.jsonl"
    header = {"type": "header", "mode": "recorded", "pages": 1, "carried_from": "a.jsonl"}
    half.write_text(json.dumps(header) + "\n")
    lanes_live.ledger_path(half).write_text('{"carried": 0.5}\n')
    with pytest.raises(ValueError, match="resume a.jsonl"):
        await lanes_live.execute(
            scratch=Scratch(admin_dsn="", api_dsn="", worker_dsn="", auth_env={}),
            out=tmp_path / "c.jsonl",
            paid=False,
            env={},
            limit_pounds=1.0,
            pages=[1],
            resume=half,
            check=lambda dsn: None,
        )
    assert not (tmp_path / "c.jsonl").exists() and not lanes_live.resumed_path(half).exists()


# --- 3: a sweep question never answered leaves its page unfinished --------------------------------------


def sweep_request(page: int) -> ModelRequest:
    text = f"> p{page}w1 zzword\n\n=== REGIONS ===\np{page}w1:drug | words p{page}w1 | looks drug"
    return ModelRequest(
        model_id=HAIKU, system="s", context={}, text=text, schema={"type": "object"}, max_tokens=1000, task_id="T-07s"
    )


async def test_a_page_whose_sweep_question_was_never_answered_is_not_finished(tmp_path: Path) -> None:
    capped = client(tmp_path, Pages(), 100)
    await capped.invoke(pages_request(2, 3, model=HAIKU))
    await capped.invoke(sweep_request(3))
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    await replay.invoke(pages_request(2, 3, model=HAIKU))
    await replay.invoke(sweep_request(3))
    await replay.invoke(sweep_request(2))
    assert replay.unanswered == 1
    assert replay.never_asked() == set() and replay.not_finished() == {2}


# --- 4: a count is not a strength -----------------------------------------------------------------------


def matched(found: dict[str, Any], wanted: dict[str, Any]) -> bool:
    return bool(live_score.match_facts([found], [wanted], by_field=True)[0])


@pytest.mark.parametrize("dose", ["1 tablet once daily", "2 puffs", "1-2 tablets", "1 to 2 tablets", "1 each morning"])
def test_a_dose_that_counts_is_not_another_strength(dose: str) -> None:
    assert matched(got("prescription", drug="Amlodipine 5mg tablets", dose=dose), AMLODIPINE)


@pytest.mark.parametrize("dose", ["10mg", "10 mg once daily", "1 x 10mg tablet", "10", "2%", "5microgram"])
def test_another_strength_is_still_a_contradiction(dose: str) -> None:
    assert not matched(got("prescription", drug="Amlodipine 5mg tablets", dose=dose), AMLODIPINE)


def test_a_count_of_the_pack_of_tablets_is_not_a_unit_of_strength() -> None:
    wanted = gold("Zzdrug 5mg 28 tablet", "Zzdrug 5mg 28 tablet", "prescription")
    assert matched(got("prescription", drug="Zzdrug 5mg", dose="1 tablet", quantity="28 tablet"), wanted)


# --- 5: the headline figures say they are strict, each with its lenient twin ----------------------------


def test_clinical_actions_and_each_lane_show_the_lenient_figure_beside_the_strict() -> None:
    wanted = gold("87 fL", "MCV 87 fL", test="MCV")
    found = {**got(value="87", unit="fL"), "value": "87 fL", "word_ids": ["p1w1"], "lane": "lane1"}
    assert MCV["value"] == wanted["value"]
    state = {"pages": {"1": {"words": []}}, "facts": [found]}
    made = lanes_report.figures(state, [], {"facts": [wanted], "action_kinds": ["result"]})
    figures = {f["name"]: f for f in made}
    for name in ("recall.clinical_actions", "recall.lane1", "precision.lane1"):
        assert (figures[name]["part"], figures[f"{name}.lenient"]["part"]) == (0, 1), name
    names = [f["name"] for f in made]
    for name in ("recall.blended", "precision.blended", "recall.clinical_actions", "recall.lane1", "precision.lane2"):
        assert f"{name}.lenient" in names, name
    shown = lanes_report.render(made).splitlines()
    for name in ("recall.blended", "precision.blended", "recall.clinical_actions", "recall.lane1"):
        strict = next(line for line in shown if line.startswith((f"{name} =", f"{name}:")))
        assert strict.endswith("[strict]"), strict
        assert any(line.startswith(f"{name} (lenient)") for line in shown), name
    assert not next(line for line in shown if line.startswith("source_type")).endswith("[strict]")
