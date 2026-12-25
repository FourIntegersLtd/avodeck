#!/usr/bin/env python3
"""CI check: the web test jobs together ran every unit test file exactly once.

CI web runs the unit tests as shards on separate machines, and the timeline's timed test on its own. This compares
what they ran (their vitest JSON reports) with one plain list of the test files, so a file that no job chose, or
that two did, fails the build.

Usage: check_web_tests_ran.py <vitest list --filesOnly --json file> <vitest JSON report>...
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path


def main(listed_file: str, reports: list[str]) -> int:
    listed = Counter(row["file"] for row in json.loads(Path(listed_file).read_text()))
    if not listed:
        print("no test files were listed")
        return 1
    ran: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    failed = []
    for path in reports:
        report = json.loads(Path(path).read_text())
        if not report["success"]:
            failed.append(path)
        for file in report["testResults"]:
            ran[file["name"]] += 1
            statuses.update(test["status"] for test in file["assertionResults"])
    missing = sorted((listed - ran).elements())
    extra = sorted((ran - listed).elements())
    for title, rows in (
        ("listed but not run", missing),
        ("run more often than listed", extra),
        ("reports of a failed run", failed),
    ):
        if rows:
            print(f"{len(rows)} {title}:")
            for row in rows[:40]:
                print(f"  {row}")
    if missing or extra or failed:
        return 1
    detail = ", ".join(f"{count} {status}" for status, count in sorted(statuses.items()))
    print(f"{len(listed)} test files, each run exactly once: {sum(statuses.values())} tests ({detail})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
