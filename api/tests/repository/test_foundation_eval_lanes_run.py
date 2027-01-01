"""The recorded form of the one paid run (work package P1h), end to end over the recorded 18-page subset: the real
job, lanes on, recorded OCR and recorded answers, on the test database. Recorded answers say nothing about a live
model's accuracy. Messages name pages and counts only (rule 6).
"""

from __future__ import annotations

import collections
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from app.core.packs import default_library
from app.evals import lanes_live
from app.evals.extraction_live import CODES, Scratch
from tests.repository.test_pipeline_support import expected, needs_bundle, subset_numbers

pytestmark = [pytest.mark.anyio, needs_bundle]


@pytest.fixture
def scratch(admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]) -> Scratch:
    return Scratch(admin_dsn=admin_dsn, api_dsn=api_dsn, worker_dsn=worker_dsn, auth_env=auth_env)


async def recorded(scratch: Scratch, out: Path, **more: Any) -> dict[str, Any]:
    options: dict[str, Any] = {"env": {}, "limit_pounds": 20.0, "pages": subset_numbers(), **more}
    return await lanes_live.execute(scratch=scratch, out=out, paid=False, check=lambda dsn: None, **options)


def named(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["name"]: f for f in result["figures"]}


# The figures that depend on how long the run took, not on what it answered.
def scores(result: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    return [
        (f["name"], f["part"], f["whole"]) for f in result["figures"] if not f["name"].startswith(("latency", "time"))
    ]


async def test_the_recorded_run_fills_every_figure_and_replays_to_the_same_scores(
    scratch: Scratch, tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    result = await recorded(scratch, tmp_path / "first.jsonl")
    assert not result["partial"], result["stopped"]
    found = named(result)
    for name in ("recall.blended", "precision.blended", "provenance", "source_type", "field_association",
                 "recall.kind.prescription", "recall.kind.result", "rate.first_pass", "pages_failed",
                 "identifiers_sent", "cost_per_1000_pages", "calls.lane1", "tokens_out.lane1"):  # fmt: skip
        assert found[name]["whole"], name
    actions = set(default_library().combine(*CODES).extraction_rules().action_kinds)
    assert not [f for f in expected("facts.json") if f["kind"] in actions and f["page"] in subset_numbers()]
    for name in ("recall.clinical_actions", "detector_precision", "time_to_first_use", "capacity_simulation"):
        assert found[name]["value"] is None, name
    assert found["provenance"]["part"] == found["provenance"]["whole"]
    assert found["identifiers_sent"]["part"] == 0
    assert found["recall.blended"]["value"] > 0.5, "the recorded answers reach the stored facts"
    saved = [json.loads(line) for line in (tmp_path / "first.jsonl").read_text().splitlines()]
    assert {"header", "answer", "state", "report"} <= {x["type"] for x in saved}
    assert saved[0]["mode"] == "recorded" and saved[0]["prices_usd"].keys() == lanes_live.PRICES.keys()

    again = await recorded(scratch, tmp_path / "again.jsonl", replay=tmp_path / "first.jsonl")
    assert again["unanswered"] == 0 and scores(again) == scores(result)

    shown = capsys.readouterr().out + caplog.text
    values = [str(f["value"]) for f in expected("facts.json") if int(f["page"]) in subset_numbers()]
    leaked = [v for v in values if len(v) > 12 and v in shown]
    assert not leaked, f"{len(leaked)} values were printed or logged"


async def test_a_run_stopped_at_the_limit_saves_what_it_paid_for(scratch: Scratch, tmp_path: Path) -> None:
    result = await recorded(scratch, tmp_path / "run.jsonl", limit_pounds=0.30)
    assert result["partial"] and result["stopped"] == "money_limit"
    assert result["spent_pounds"] <= 0.30
    saved = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()]
    assert saved[-1]["type"] == "report" and saved[-1]["partial"]


def answers(path: Path) -> list[dict[str, Any]]:
    return [x for x in (json.loads(line) for line in path.read_text().splitlines()) if x["type"] == "answer"]


def asked(saved: list[dict[str, Any]]) -> collections.Counter[str]:
    """Each page's question, or the whole request's where it has no pages."""
    return collections.Counter(key for x in saved for key in ([k for _, k in x["pages"]] or [x["key"]]))


def state_of(path: Path) -> dict[str, Any]:
    return next(x for x in (json.loads(line) for line in path.read_text().splitlines()) if x["type"] == "state")


async def test_the_recorded_answers_pass_coverage_and_completeness(scratch: Scratch, tmp_path: Path) -> None:
    await recorded(scratch, tmp_path / "run.jsonl")
    state = state_of(tmp_path / "run.jsonl")
    first = [(r["page"], r["lanes"][0]) for r in state["reports"] if r["lanes"]]
    assert first
    uncovered = [page for page, lane in first if "coverage" in lane["reasons"] and lane["facts"]]
    assert not uncovered, f"pages with facts failed coverage: {uncovered}"
    incomplete = [page for page, lane in first if "refused_value" in lane["reasons"]]
    assert len(incomplete) <= 2, f"recorded answers were refused or incomplete on pages {incomplete}"


async def test_a_replay_that_asks_what_was_never_saved_is_partial(scratch: Scratch, tmp_path: Path) -> None:
    await recorded(scratch, tmp_path / "run.jsonl", env={"LANE_QA_SAMPLE_RATE": "0"})
    again = await recorded(
        scratch, tmp_path / "again.jsonl", env={"LANE_QA_SAMPLE_RATE": "1"}, replay=tmp_path / "run.jsonl"
    )
    assert again["unanswered"] > 0 and again["partial"] and again["stopped"] == "unanswered_in_replay"


async def test_a_replay_reports_the_cost_of_a_paid_answer_it_never_asks_for(scratch: Scratch, tmp_path: Path) -> None:
    """The saved run asked one question twice; the replay takes the first answer."""
    result = await recorded(scratch, tmp_path / "run.jsonl")
    lines = (tmp_path / "run.jsonl").read_text().splitlines()
    twice = next(n for n, line in enumerate(lines) if json.loads(line)["type"] == "answer")
    (tmp_path / "twice.jsonl").write_text("\n".join([*lines[: twice + 1], *lines[twice:]]) + "\n")
    spent = lanes_live.spent_usd(tmp_path / "run.jsonl") + json.loads(lines[twice])["pounds"] * lanes_live.USD_PER_GBP
    lanes_live.ledger_path(tmp_path / "twice.jsonl").write_text(json.dumps({"carried": spent}) + "\n")
    again = await recorded(scratch, tmp_path / "again.jsonl", replay=tmp_path / "twice.jsonl")
    assert not again["partial"] and again["spent_pounds"] == 0
    before, after = named(result), named(again)
    left = after["cost_pounds.answers_not_used"]
    assert before["cost_pounds.answers_not_used"]["part"] == 0 < left["part"]
    more = after["cost_per_1000_pages"]["part"] - before["cost_per_1000_pages"]["part"]
    assert more == pytest.approx(left["part"] * 1000)


async def test_a_run_stopped_half_way_and_resumed_scores_as_an_unbroken_one(scratch: Scratch, tmp_path: Path) -> None:
    whole = await recorded(scratch, tmp_path / "whole.jsonl")
    half = whole["spent_pounds"] / 2
    stopped = await recorded(scratch, tmp_path / "half.jsonl", limit_pounds=half)
    assert stopped["stopped"] == "money_limit"
    read = named(stopped)["pages_read"]
    assert 0 < read["part"] < read["whole"] == len(subset_numbers())

    resumed = await recorded(scratch, tmp_path / "rest.jsonl", resume=tmp_path / "half.jsonl")
    assert not resumed["partial"], resumed["stopped"]
    assert scores(resumed) == scores(whole)
    assert resumed["spent_pounds"] == pytest.approx(
        lanes_live.spent_usd(tmp_path / "rest.jsonl") / lanes_live.USD_PER_GBP
    )
    assert resumed["spent_pounds"] >= stopped["spent_pounds"], "what was already spent still counts"
    first, rest, unbroken = (answers(tmp_path / n) for n in ("half.jsonl", "rest.jsonl", "whole.jsonl"))
    new = [x for x in rest if not x.get("served")]
    assert not (asked(first) + asked(new)) - asked(unbroken), "no saved request is sent again"
    new_pounds = sum(x["pounds"] for x in new)
    assert resumed["spent_pounds"] == pytest.approx(stopped["spent_pounds"] + new_pounds)
    assert named(resumed)["time_to_complete_seconds"]["value"] is None


async def test_the_old_pipeline_runs_on_the_same_pages_and_replays_to_the_same_scores(
    scratch: Scratch, tmp_path: Path
) -> None:
    result = await recorded(scratch, tmp_path / "old.jsonl", pipeline="old")
    assert not result["partial"], result["stopped"]
    found = named(result)
    for name in ("recall.blended", "precision.blended", "provenance", "source_type", "field_association",
                 "pages_failed", "identifiers_sent", "cost_per_1000_pages"):  # fmt: skip
        assert found[name]["whole"], name
    assert found["recall.blended"]["value"] > 0.5, "the recorded answers reach the stored facts"
    assert found["identifiers_sent"]["part"] == 0
    saved = [json.loads(line) for line in (tmp_path / "old.jsonl").read_text().splitlines()]
    assert saved[0]["pipeline"] == "old" and saved[0]["page_numbers"] == list(subset_numbers())
    assert {x["model"] for x in saved if x["type"] == "answer"} == {"claude-sonnet-4-6"}, "one model, no lanes"
    assert next(x for x in saved if x["type"] == "state")["reports"] == []

    again = await recorded(scratch, tmp_path / "again.jsonl", pipeline="old", replay=tmp_path / "old.jsonl")
    assert again["unanswered"] == 0 and scores(again) == scores(result)


async def test_an_old_pipeline_run_stopped_at_the_limit_is_scored_on_what_it_read(
    scratch: Scratch, tmp_path: Path
) -> None:
    result = await recorded(scratch, tmp_path / "old.jsonl", pipeline="old", limit_pounds=0.60)
    assert result["partial"] and result["stopped"] == "money_limit" and result["spent_pounds"] <= 0.60
    state = next(x for x in map(json.loads, (tmp_path / "old.jsonl").read_text().splitlines()) if x["type"] == "state")
    read = set(state["read"])
    assert read and read < set(subset_numbers())
    assert read == {n for n in state["asked"] if not state["pages"][str(n)]["failed"]}
    assert named(result)["recall.blended"]["whole"] > 0
