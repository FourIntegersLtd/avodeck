"""ci-api.yml: no job can fail, or go missing, without the last job failing too."""

from __future__ import annotations

import os
import re
import subprocess
import sys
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


def test_every_api_test_has_a_time_limit_well_above_the_slowest_test() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    assert int(workflow["env"]["PYTEST_TIMEOUT"]) >= 300
    for job in JOBS.values():  # none takes the limit away again
        for step in job.get("steps", []):
            assert "PYTEST_TIMEOUT" not in step.get("env", {}) and "--timeout=0" not in step.get("run", "")


def test_a_test_that_loops_for_ever_fails_by_name_and_says_where_it_was(tmp_path: Path) -> None:
    (tmp_path / "test_zz_stuck.py").write_text("def test_zz_stuck():\n    while True:\n        pass\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "COV_"))}
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path,
        env={**env, "PYTEST_TIMEOUT": "2"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 1, run.stdout + run.stderr
    assert "test_zz_stuck" in run.stdout and "while True" in run.stdout and "Timeout" in run.stdout

