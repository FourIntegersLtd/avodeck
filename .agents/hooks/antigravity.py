#!/usr/bin/env python3
"""Run the hooks in .claude/hooks from Antigravity: `antigravity.py pre|post|stop`, as .agents/hooks.json does.

What Antigravity sends is rewritten for the Claude scripts, and what they say becomes the JSON answer Antigravity
reads. Antigravity ignores a hook that fails, so this one always answers, and an edit it cannot check is refused.
It can only be told something when it stops, so anything seen earlier is kept until then.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAMES = {"Path": "file_path", "CommandLine": "command"}


def run(script: str, event: dict, limit: int) -> tuple[str, str]:
    """(what blocks the agent, a note for the user). Raises when the script did not give an answer."""
    path = ROOT / ".claude" / "hooks" / script
    if not path.is_file():  # Python would exit 2, which reads as "blocked"
        raise RuntimeError(f"{script} is missing")
    proc = subprocess.run([sys.executable, str(path)], input=json.dumps(event),
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)}, capture_output=True, text=True,
                          check=False, timeout=limit)
    if proc.returncode == 2:
        return proc.stderr.strip(), ""
    if proc.returncode != 0:
        raise RuntimeError(f"{script} exited {proc.returncode}: " + "".join(proc.stderr.strip().splitlines()[-1:]))
    return "", json.loads(proc.stdout).get("systemMessage", "") if proc.stdout.strip() else ""


def kept(data: dict) -> tuple[Path, dict]:
    """What this conversation has still to be told, and what it has been told, in the repository's git folder."""
    common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"], capture_output=True,
                            text=True, check=True).stdout.strip()
    name = re.sub(r"[^A-Za-z0-9-]", "", str(data.get("conversationId") or "none"))
    path = ROOT / common / "antigravity-hooks" / name
    try:
        return path, json.loads(path.read_text())
    except (OSError, ValueError):
        return path, {"waiting": [], "said": []}


def keep(path: Path, value: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value))


def look(data: dict) -> None:
    """Notes where work is happening and how the tests stand, and keeps any complaint for the end."""
    complaint, _ = run("guard_tests.py", {**event_for_claude(data), "hook_event_name": "PostToolUse"}, 25)
    if complaint:
        path, value = kept(data)
        value["waiting"].append(complaint)
        keep(path, value)


def event_for_claude(data: dict) -> dict:
    args = (data.get("toolCall") or {}).get("args") or {}
    return {
        "cwd": data.get("cwd") or str(ROOT),
        "session_id": data.get("conversationId"),
        "tool_input": {new: args[old] for old, new in NAMES.items() if old in args},
    }


def is_command(data: dict) -> bool:
    return (data.get("toolCall") or {}).get("name") == "run_command"


def pre(data: dict) -> dict:
    """Refuses an edit to a frozen test. Also looks before the tool runs: only this payload's shape is known."""
    event = event_for_claude(data)
    if not is_command(data):
        if not event["tool_input"].get("file_path"):
            raise ValueError("no file path in the tool call")
        reason, _ = run("guard_tests.py", {**event, "hook_event_name": "PreToolUse"}, 25)
        if reason:
            return {"decision": "deny", "reason": reason}
    look(data)
    return {}


def post(data: dict) -> dict:
    look(data)
    return {}


def stop(data: dict) -> dict:
    again = bool(data.get("continuationActive"))
    reason, note = run("finish_check.py", {**event_for_claude(data), "hook_event_name": "Stop",
                                           "stop_hook_active": again}, 580)
    path, value = kept(data)
    say = [*value["waiting"], reason]
    if note and note not in value["said"] and not note.startswith("Tests were still failing"):  # it was told why
        value["said"].append(note)
        say.append(f"Tell the user: {note}")
    value["waiting"] = []
    keep(path, value)
    say = [s for s in say if s]
    return {"decision": "continue", "reason": "\n\n".join(say)} if say else {}


def failed(event: str, data: dict) -> dict:
    if event == "pre" and not is_command(data):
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
        print(f"antigravity hook: {type(exc).__name__}: {exc}", file=sys.stderr)
        answer = failed(event, data if isinstance(data, dict) else {})
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
