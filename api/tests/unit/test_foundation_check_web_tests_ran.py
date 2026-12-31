"""scripts/check_web_tests_ran.py: CI web fails unless its parallel jobs together ran every test file once."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_web_tests_ran.py"
A, B, C = "/w/src/a.test.ts", "/w/src/b.test.tsx", "/w/src/c.test.tsx"


@pytest.fixture
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_web_tests_ran", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def result(script: ModuleType, tmp_path: Path, listed: list[str], *runs: list[str], success: bool = True) -> int:
    (tmp_path / "listed.json").write_text(json.dumps([{"file": f} for f in listed]))
    reports = []
    for i, files in enumerate(runs):
        report = tmp_path / f"{i}.json"
        rows = [{"name": f, "assertionResults": [{"status": "passed"}, {"status": "passed"}]} for f in files]
        report.write_text(json.dumps({"success": success, "testResults": rows}))
        reports.append(str(report))
    code: int = script.main(str(tmp_path / "listed.json"), reports)
    return code


def test_jobs_that_share_the_files_between_them_pass_and_say_how_many(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert result(script, tmp_path, [A, B, C], [A, B], [C]) == 0
    assert "3 test files, each run exactly once: 6 tests" in capsys.readouterr().out


def test_a_file_that_no_job_ran_fails(script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert result(script, tmp_path, [A, B, C], [A], [C]) == 1
    assert B in capsys.readouterr().out


def test_a_file_that_two_jobs_ran_fails(script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert result(script, tmp_path, [A, B], [A, B], [B]) == 1
    assert B in capsys.readouterr().out


def test_a_file_that_ran_but_was_not_listed_fails(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, [A], [A, B]) == 1


def test_a_report_that_did_not_succeed_fails(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, [A], [A], success=False) == 1


def test_an_empty_list_fails_rather_than_agreeing_with_no_reports(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, []) == 1
