#!/usr/bin/env python3
"""Splits the API test files between CI's test jobs, so that they take about the same time.

Usage:  shard_api_tests.py <shard 1..N> <N>              prints that shard's test files, longest first
        shard_api_tests.py --quiet                       prints the files in no shard: they run alone
        shard_api_tests.py --durations <junit.xml>...    prints a new api/.test_durations.json from JUnit reports

A file is never split. Longest first, each goes to the shard with the least to do, by the seconds recorded in
api/.test_durations.json. A file that is not in there (a new one) is weighed by its length, so it always runs
somewhere; out-of-date seconds only make the shards uneven. Every job works out the same split by itself, and
scripts/check_tests_ran.py proves afterwards that together they ran every test once.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

API = Path(__file__).resolve().parent.parent / "api"
DURATIONS = API / ".test_durations.json"
# These assert a wall-clock limit well under a second, so what runs beside them on the machine can fail them. CI runs
# them one at a time, with nothing beside them.
QUIET = (
    "tests/http/test_reader_search_cache_routes.py",
    "tests/unit/test_foundation_pool_limits.py",
    "tests/unit/test_foundation_sandbox_speed.py",
    "tests/unit/test_write_lint_regex.py",
)


def test_files() -> list[str]:
    """Every file pytest would collect: its two default name patterns, under `testpaths`."""
    found = {p for pattern in ("test_*.py", "*_test.py") for p in (API / "tests").rglob(pattern)}
    return sorted(p.relative_to(API).as_posix() for p in found)


def weights(files: list[str]) -> dict[str, float]:
    known: dict[str, float] = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    lines = {f: len((API / f).read_text().splitlines()) + 1 for f in files}
    timed = [f for f in files if f in known]
    per_line = sum(known[f] for f in timed) / sum(lines[f] for f in timed) if timed else 1.0
    return {f: known[f] if f in known else lines[f] * per_line for f in files}


def split(count: int) -> list[list[str]]:
    weight = weights([f for f in test_files() if f not in QUIET])
    if len(weight) < count:
        sys.exit(f"{len(weight)} test files cannot fill {count} shards")  # pytest given no files would run them all
    loads = [0.0] * count
    shards: list[list[str]] = [[] for _ in range(count)]
    for f in sorted(weight, key=lambda f: (-weight[f], f)):
        i = min(range(count), key=lambda i: (loads[i], len(shards[i]), i))
        loads[i] += weight[f]
        shards[i].append(f)
    return shards


def durations_from_junit(reports: list[str]) -> dict[str, float]:
    total: dict[str, float] = defaultdict(float)
    for report in reports:
        for case in ET.parse(report).getroot().iter("testcase"):
            # the class name is the dotted module path, then perhaps a class
            parts = case.get("classname", "").split(".")
            while parts and not (API / "/".join(parts)).with_suffix(".py").exists():
                parts.pop()
            if parts:
                total["/".join(parts) + ".py"] += float(case.get("time", 0))
    return {f: round(seconds, 2) for f, seconds in sorted(total.items())}


if __name__ == "__main__":
    if sys.argv[1] == "--durations":
        print(json.dumps(durations_from_junit(sys.argv[2:]), indent=1))
    elif sys.argv[1] == "--quiet":
        print("\n".join(QUIET))
    else:
        print("\n".join(split(int(sys.argv[2]))[int(sys.argv[1]) - 1]))
