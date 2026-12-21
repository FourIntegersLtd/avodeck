"""scripts/check_tests_ran.py: CI fails unless its two pytest runs together ran every collected test once."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_tests_ran.py"
COLLECTED = ["tests/unit/test_a.py::test_one", "tests/unit/test_a.py::TestB::test_two[x::y]"]
ONE = ("tests.unit.test_a", "test_one")
TWO = ("tests.unit.test_a.TestB", "test_two[x::y]")


@pytest.fixture
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_tests_ran", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def result(script: ModuleType, tmp_path: Path, collected: list[str], *runs: list[tuple[str, str]]) -> int:
    (tmp_path / "collected.txt").write_text("\n".join(collected))
    reports = []
    for i, cases in enumerate(runs):
        rows = "".join(f'<testcase classname="{c}" name="{n}"/>' for c, n in cases)
        report = tmp_path / f"{i}.xml"
        report.write_text(f"<testsuites><testsuite>{rows}</testsuite></testsuites>")
        reports.append(str(report))
    code: int = script.main(str(tmp_path / "collected.txt"), reports)
    return code


def test_two_runs_that_share_the_tests_between_them_pass(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, COLLECTED, [ONE], [TWO]) == 0


def test_a_test_that_neither_run_chose_fails(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert result(script, tmp_path, COLLECTED, [ONE], []) == 1
    assert "test_two[x::y]" in capsys.readouterr().out


def test_a_test_that_both_runs_chose_fails(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, COLLECTED, [ONE, TWO], [ONE]) == 1


def test_an_empty_collection_fails_rather_than_agreeing_with_an_empty_run(script: ModuleType, tmp_path: Path) -> None:
    assert result(script, tmp_path, [], []) == 1


def test_a_test_skipped_because_its_file_was_split_between_workers_fails(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A summary test judges only when its whole file ran in one process; skipped for that reason, it judged nothing."""
    (tmp_path / "collected.txt").write_text(COLLECTED[0])
    report = tmp_path / "split.xml"
    for message, code in (("only 3 of 9 requests ran in this process", 1), ("model files not present", 0)):
        report.write_text(
            f'<testsuites><testsuite><testcase classname="{ONE[0]}" name="{ONE[1]}">'
            f'<skipped type="pytest.skip" message="{message}"/></testcase></testsuite></testsuites>'
        )
        assert script.main(str(tmp_path / "collected.txt"), [str(report)]) == code
    assert "test_one" in capsys.readouterr().out
