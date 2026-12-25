"""ci-api.yml: no job can fail, or go missing, without the last job failing too."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci-api.yml"
JOBS: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())["jobs"]


def test_the_last_job_always_runs_needs_every_other_job_and_judges_first() -> None:
    last = JOBS["api"]
    assert last["if"] == "always()"
    assert set(last["needs"]) == set(JOBS) - {"api"}
    verdict = last["steps"][1]
    assert "if" not in verdict and "continue-on-error" not in verdict
    rules = dict(re.findall(r"([\w-]+)=(\w+)", verdict["run"]))
    asked_for = {job: re.findall(r"^needs\.decide\.outputs\.(\w+) == 'true'$", spec.get("if", ""))
                 for job, spec in JOBS.items() if job not in {"api", "decide"}}  # fmt: skip
    assert {job: [flag] for job, flag in rules.items()} == asked_for


def test_nothing_after_the_verdict_runs_when_it_fails() -> None:
    for step in JOBS["api"]["steps"][2:]:
        assert not re.search(r"always\(\)|failure\(\)|cancelled\(\)", step.get("if", ""))


def test_no_job_or_step_hides_a_failure() -> None:
    assert "continue-on-error" not in WORKFLOW.read_text()


def test_the_shards_are_numbered_from_one_and_counted_by_the_matrix() -> None:
    shards = JOBS["tests"]["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1))
    assert JOBS["tests"]["strategy"]["fail-fast"] is False
    assert any("${{ matrix.shard }} ${{ strategy.job-total }}" in s.get("run", "") for s in JOBS["tests"]["steps"])


def test_the_files_no_shard_runs_are_run_by_the_real_database_job() -> None:
    runs = [s.get("run", "") for s in JOBS["real-database"]["steps"]]
    assert any("shard_api_tests.py --quiet" in run and '-m "not serial_db"' in run for run in runs)
