#!/usr/bin/env python3
"""Run the hooks in .claude/hooks from Antigravity: `antigravity.py pre|post|stop`, as .agents/hooks.json does.

Only the words differ: what Antigravity sends is rewritten for the Claude scripts, and their exit code becomes the
JSON answer Antigravity reads. Antigravity ignores a hook that fails, so this one always answers, and an edit it
cannot check is refused.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAMES = {"Path": "file_path", "CommandLine": "command"}


def run(script: str, event: dict, limit: int) -> tuple[bool, str]:
    """(blocked, what to tell the agent). Raises when the script did not give an answer."""
    proc = subprocess.run([sys.executable, str(ROOT / ".claude" / "hooks" / script)], input=json.dumps(event),
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)}, capture_output=True, text=True,
                          check=False, timeout=limit)
    if proc.returncode not in (0, 2):
        raise RuntimeError(f"{script} exited {proc.returncode}")
    return proc.returncode == 2, proc.stderr.strip()


def event_for_claude(data: dict) -> dict:
    args = (data.get("toolCall") or {}).get("args") or {}
    return {
        "cwd": data.get("cwd") or str(ROOT),
        "session_id": data.get("conversationId"),
        "tool_input": {new: args[old] for old, new in NAMES.items() if old in args},
    }


def pre(data: dict) -> dict:
    event = event_for_claude(data)
    if not event["tool_input"].get("file_path"):
        raise ValueError("no file path in the tool call")
    blocked, reason = run("guard_tests.py", {**event, "hook_event_name": "PreToolUse"}, 25)
    return {"decision": "deny", "reason": reason} if blocked else {}


def post(data: dict) -> dict:
    """Notes where work is happening and how the tests stood; Antigravity cannot be told anything here."""
    run("guard_tests.py", {**event_for_claude(data), "hook_event_name": "PostToolUse"}, 55)
    return {}


def stop(data: dict) -> dict:
    event = {**event_for_claude(data), "hook_event_name": "Stop", "stop_hook_active": bool(data.get("continuationActive"))}
    blocked, reason = run("finish_check.py", event, 580)
    return {"decision": "continue", "reason": reason} if blocked else {}


def failed(event: str, data: dict) -> dict:
    if event == "pre":
        return {"decision": "deny", "reason": "Blocked: the frozen-test check could not run on this edit. Tell the user."}
    if event == "stop" and not data.get("continuationActive"):
        return {"decision": "continue", "reason": "The end-of-work check could not run. Tell the user."}
    return {}


def main() -> None:
    event = sys.argv[1] if len(sys.argv) > 1 else "pre"
    data: dict = {}
    try:
        data = json.load(sys.stdin)
        answer = {"pre": pre, "post": post, "stop": stop}[event](data)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, Antigravity must get an answer
        print(f"antigravity hook: {type(exc).__name__}", file=sys.stderr)
        answer = failed(event, data if isinstance(data, dict) else {})
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
