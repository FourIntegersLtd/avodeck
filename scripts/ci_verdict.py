#!/usr/bin/env python3
"""The last CI job: did every job that should have run pass?

GitHub counts a skipped job as a success, so this does not trust the colour of a run. It reads `needs` and fails
unless `decide` succeeded, every job it asked for succeeded, and every other job was skipped.

Usage: NEEDS='${{ toJSON(needs) }}' ci_verdict.py <job>=<output of decide that asks for it>...
"""

from __future__ import annotations

import json
import os
import sys


def main(needs_json: str, rules: list[str]) -> int:
    needs = json.loads(needs_json)
    decide = needs.pop("decide", {})
    wanted = dict(rule.split("=", 1) for rule in rules)
    flags = decide.get("outputs", {})
    wrong = []
    if decide.get("result") != "success":
        wrong.append(f"decide: {decide.get('result')}")
    for job in sorted(set(needs) ^ set(wanted)):
        wrong.append(f"{job}: needs and the rules given to this script do not both name it")
    for job in sorted(set(needs) & set(wanted)):
        result, flag = needs[job].get("result"), flags.get(wanted[job])
        should_be = {"true": "success", "false": "skipped"}.get(flag)
        print(f"{job}: {result} ({wanted[job]}={flag})")
        if should_be is None or result != should_be:
            wrong.append(f"{job}: {result}, should be {should_be or 'decided'}")
    print(f"decided: {flags.get('reason')}")
    if wrong:
        print("FAILED\n  " + "\n  ".join(wrong))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(os.environ["NEEDS"], sys.argv[1:]))
