"""scripts/shard_api_tests.py: CI's test jobs each run some of the test files, and together every file once."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "shard_api_tests.py"


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The script, looking at a small made-up `api/` folder."""
    spec = importlib.util.spec_from_file_location("shard_api_tests", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "API", tmp_path)
    monkeypatch.setattr(module, "DURATIONS", tmp_path / ".test_durations.json")
    return module


def files(api: Path, lines: dict[str, int], seconds: dict[str, float] | None = None) -> None:
    for name, count in lines.items():
        path = api / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n" * count)
    if seconds is not None:
        (api / ".test_durations.json").write_text(json.dumps(seconds))


def test_every_file_is_in_exactly_one_shard_known_or_not(script: ModuleType, tmp_path: Path) -> None:
    known = {f"tests/unit/test_{i}.py": float(i) for i in range(20)}
    files(tmp_path, dict.fromkeys(known, 5) | {"tests/http/test_new.py": 50, "tests/http/other_test.py": 1}, known)
    shards = script.split(3)
    assert sorted(f for shard in shards for f in shard) == sorted(
        [*known, "tests/http/test_new.py", "tests/http/other_test.py"]
    )
    assert shards == script.split(3)  # every job works it out by itself, so it must not vary


def test_the_shards_take_about_the_same_time_and_start_with_the_longest_file(
    script: ModuleType, tmp_path: Path
) -> None:
    known = {f"tests/test_{i}.py": float(s) for i, s in enumerate([90, 60, 50, 40, 30, 20, 10])}
    files(tmp_path, dict.fromkeys(known, 1), known)
    shards = script.split(2)
    assert [sum(known[f] for f in shard) for shard in shards] == [150.0, 150.0]
    for shard in shards:
        assert [known[f] for f in shard] == sorted((known[f] for f in shard), reverse=True)


def test_a_file_nobody_has_timed_is_weighed_by_its_length(script: ModuleType, tmp_path: Path) -> None:
    files(
        tmp_path,
        {"tests/test_a.py": 10, "tests/test_b.py": 10, "tests/test_long.py": 100},
        {"tests/test_a.py": 1.0, "tests/test_b.py": 1.0},
    )
    assert script.split(2) == [["tests/test_long.py"], ["tests/test_a.py", "tests/test_b.py"]]


def test_a_recorded_file_that_no_longer_exists_is_not_run(script: ModuleType, tmp_path: Path) -> None:
    files(tmp_path, {"tests/test_a.py": 1, "tests/test_b.py": 1}, {"tests/test_gone.py": 99.0})
    assert sorted(f for shard in script.split(2) for f in shard) == ["tests/test_a.py", "tests/test_b.py"]


def test_more_shards_than_files_is_refused_because_pytest_without_files_runs_them_all(
    script: ModuleType, tmp_path: Path
) -> None:
    files(tmp_path, {"tests/test_a.py": 1})
    with pytest.raises(SystemExit):
        script.split(2)


def test_a_file_that_times_the_machine_is_in_no_shard_because_it_runs_alone(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files(tmp_path, {"tests/test_a.py": 1, "tests/test_b.py": 1, "tests/test_timed.py": 1})
    monkeypatch.setattr(script, "QUIET", ("tests/test_timed.py",))
    assert sorted(f for shard in script.split(2) for f in shard) == ["tests/test_a.py", "tests/test_b.py"]


def test_the_files_that_run_alone_exist(script: ModuleType) -> None:
    api = SCRIPT.parents[1] / "api"
    assert script.QUIET and all((api / f).is_file() for f in script.QUIET)


def test_the_durations_come_from_the_reports_by_file(script: ModuleType, tmp_path: Path) -> None:
    files(tmp_path, {"tests/unit/test_a.py": 1, "tests/unit/test_b.py": 1})
    report = tmp_path / "a.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.unit.test_a" name="x" time="1.5"/>'
        '<testcase classname="tests.unit.test_a.TestC" name="y" time="2"/>'
        '<testcase classname="tests.unit.test_b" name="z" time="0.25"/></testsuite></testsuites>'
    )
    assert script.durations_from_junit([str(report)]) == {"tests/unit/test_a.py": 3.5, "tests/unit/test_b.py": 0.25}
