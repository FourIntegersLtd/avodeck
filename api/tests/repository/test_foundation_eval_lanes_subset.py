"""The same end-to-end check as `test_foundation_eval_lanes_run`, with what the 18-page subset can truly show: it
holds no fact of a clinical-action kind, so that figure is "not measured" there. The other file's first test asks
for a count of them and cannot pass; see the pull request. Messages name pages and counts only (rule 6).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from app.core.packs import default_library
from app.evals import lanes_live
from app.evals.extraction_live import CODES, Scratch
from tests.repository.test_foundation_eval_lanes_run import named, recorded, scores, scratch  # noqa: F401
from tests.repository.test_pipeline_support import expected, subset_numbers

pytestmark = pytest.mark.anyio


async def test_the_recorded_subset_run_saves_its_figures_and_replays_to_the_same_scores(
    scratch: Scratch,  # noqa: F811
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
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
    values = [str(f["value"]) for f in expected("facts.json") if f["page"] in subset_numbers()]
    leaked = [v for v in values if len(v) > 12 and v in shown]
    assert not leaked, f"{len(leaked)} values were printed or logged"
