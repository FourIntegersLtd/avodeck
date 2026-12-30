#!/usr/bin/env python3
"""Keep the tests frozen while code is written, and the rule tests frozen outside the red phase.

PreToolUse (Edit, Write): blocks the edit before it happens.
PostToolUse (Edit, Write, Bash): looks at the files themselves, because most edits are made through Bash. It cannot
undo a change, so it tells Claude (exit 2, stderr) to put the test back; each changed version is reported once.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from checkout import checkout_of, is_frozen, is_rule_test, worked_in


def why(rel: str, phase: str) -> str:
    if is_rule_test(rel):
        return (f"{rel} is a non-negotiable rule test. Change it only in the red phase, "
                "and only with the foundation owner's approval.")
    return f"you are in the '{phase}' phase, so tests are frozen ({rel})."


def before_edit(data: dict) -> int:
    path = (data.get("tool_input") or {}).get("file_path")
    checkout = checkout_of(Path(data.get("cwd") or ".") / path) if path else None
    if checkout is None:
        return 0
    rel = str((Path(data.get("cwd") or ".") / path).resolve().relative_to(checkout.root))
    if not is_frozen(rel, checkout.phase):
        return 0
    print(f"Blocked: {why(rel, checkout.phase)} Make the code pass the existing tests. "
          "If a test is wrong, stop and explain why to the user.", file=sys.stderr)
    return 2


def after_tool(data: dict) -> int:
    session = str(data.get("session_id") or "")
    messages = []
    for checkout in worked_in(data):
        start = checkout.start()
        changed = checkout.changed_frozen_tests(start)
        new = {p: blob for p, blob in changed.items() if start["reported"].get(f"{session}:{p}") != blob}
        if new:
            start["reported"].update({f"{session}:{p}": blob for p, blob in new.items()})
            checkout.save("frozen.json", start)
            messages += [f"- {why(p, checkout.phase)} In {checkout.root}" for p in sorted(new)]
    if not messages:
        return 0
    print("A frozen test was changed:\n" + "\n".join(messages) + "\nIf you changed it, put it back as it was and make "
          "the code pass it. If the test is wrong, stop and explain why to the user.", file=sys.stderr)
    return 2


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    return after_tool(data) if data.get("hook_event_name") == "PostToolUse" else before_edit(data)


if __name__ == "__main__":
    sys.exit(main())
