#!/usr/bin/env python3
"""CI check: the test runs together ran every collected test exactly once.

The API tests run as two pytest runs (in parallel, then the tests that need the real database), chosen by a
marker. This compares what they ran (their JUnit reports) with one plain collection, so a test that neither
run chose, or that both did, fails the build. So does a summary test that skipped itself because its file was
split between workers (`--dist loadfile` keeps a file whole).

Usage: check_tests_ran.py <collected ids, one a line> <junit.xml>...
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

# a few parametrised tests put a random uuid in their id
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# pytest writes a character XML cannot hold as #xNN in the report; compare without either form
UNPRINTABLE = re.compile(r"#x[0-9A-Fa-f]{2,4}|[^\x20-\x7e]")


def norm(text: str) -> str:
    return UNPRINTABLE.sub("?", UUID.sub("<uuid>", text))


def from_collection(node_id: str) -> tuple[str, str]:
    """`tests/a/test_b.py::Class::test_c[x]` as JUnit names it: (`tests.a.test_b.Class`, `test_c[x]`)."""
    path, _, rest = node_id.partition("::")
    head, bracket, params = rest.partition("[")
    *classes, function = head.split("::")
    module = path.removesuffix(".py").replace("/", ".")
    return norm(".".join([module, *classes])), norm(function + bracket + params)


def from_reports(paths: list[str]) -> Counter[tuple[str, str]]:
    ran: Counter[tuple[str, str]] = Counter()
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):
            if case.get("classname"):  # a module skipped as a whole has no class name and no collected ids
                ran[(norm(case.get("classname", "")), norm(case.get("name", "")))] += 1
    return ran


def judged_nothing(paths: list[str]) -> list[tuple[str, str]]:
    """Tests that read what the rest of their file did, and skipped because another worker ran part of it."""
    return [
        (case.get("classname", ""), case.get("name", ""))
        for path in paths
        for case in ET.parse(path).getroot().iter("testcase")
        if any("in this process" in skip.get("message", "") for skip in case.iter("skipped"))
    ]


def main(collected_file: str, reports: list[str]) -> int:
    lines = [line.strip() for line in Path(collected_file).read_text().splitlines() if "::" in line]
    if not lines:
        print("no tests were collected")
        return 1
    collected = Counter(from_collection(line) for line in lines)
    ran = from_reports(reports)
    missing = sorted((collected - ran).elements())
    extra = sorted((ran - collected).elements())
    split = judged_nothing(reports)
    for title, rows in (("collected but not run", missing), ("run more often than collected", extra), ("skipped: file split", split)):
        if rows:
            print(f"{len(rows)} {title}:")
            for classname, name in rows[:40]:
                print(f"  {classname}::{name}")
    if missing or extra or split:
        return 1
    print(f"{sum(collected.values())} tests collected, each run exactly once")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
