"""scripts/ci_verdict.py: the last CI job passes only when every job that should have run passed."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ci_verdict.py"
RULES = ["static=tests", "tests=tests", "fuzz=fuzz"]


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ci_verdict", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verdict(
    script: ModuleType,
    tests: str = "true",
    fuzz: str = "true",
    rules: list[str] = RULES,
    results: dict[str, str] | None = None,
) -> int:
    ran = {"static": tests, "tests": tests, "fuzz": fuzz}
    needs: dict[str, dict[str, Any]] = {
        job: {"result": "success" if flag == "true" else "skipped", "outputs": {}} for job, flag in ran.items()
    }
    needs["decide"] = {"result": "success", "outputs": {"tests": tests, "fuzz": fuzz, "reason": "code changed"}}
    for job, result in (results or {}).items():
        needs.setdefault(job, {"outputs": {}})["result"] = result
    code: int = script.main(json.dumps(needs), rules)
    return code


@pytest.mark.parametrize(
    ("tests", "fuzz"), [("true", "true"), ("true", "false"), ("false", "true"), ("false", "false")]
)
def test_it_passes_when_what_was_asked_for_passed_and_the_rest_was_skipped(
    script: ModuleType, tests: str, fuzz: str
) -> None:
    assert verdict(script, tests, fuzz) == 0


@pytest.mark.parametrize("job", ["static", "tests", "fuzz"])
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", ""])
def test_a_job_that_should_have_run_and_did_not_pass_fails_it(
    script: ModuleType, job: str, result: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert verdict(script, results={job: result}) == 1
    assert job in capsys.readouterr().out


@pytest.mark.parametrize("result", ["failure", "cancelled", "success"])
def test_a_job_that_should_have_been_skipped_and_was_not_fails_it(script: ModuleType, result: str) -> None:
    assert verdict(script, tests="false", results={"static": result}) == 1


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_no_decision_fails_it_whatever_the_others_say(script: ModuleType, result: str) -> None:
    assert verdict(script, results={"decide": result}) == 1


def test_a_decision_that_is_neither_true_nor_false_fails_it(script: ModuleType) -> None:
    assert verdict(script, tests="") == 1


def test_a_needed_job_without_a_rule_or_a_rule_without_its_job_fails_it(script: ModuleType) -> None:
    assert verdict(script, results={"extra": "success"}) == 1
    assert verdict(script, rules=[*RULES, "gone=tests"]) == 1
