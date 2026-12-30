#!/usr/bin/env python3
"""Stop and SubagentStop hook: one check when the work ends, in place of a test run after every edit.

In the implement and refactor phases it runs the tests of the slices that changed, on the side (api or web) that
changed, and the rule tests when a shared file changed. A failure sends Claude back to work (exit 2). It never does so
for ever: Claude may stop to explain when nothing changed since the last failure, and after MAX_TRIES in a row.
A side that already passed with the same content is not run again. An owner agent is checked on its own slice.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from checkout import FROZEN_PHASES, Checkout, worked_in

MAX_TRIES = 3
TIME_LIMIT = 540  # seconds, under the hook's own limit in settings.json
FOUNDERS_PORTS = {"55322", "56322"}  # on the founder's Mac these are the app and founder databases
SHARED = "shared"
API_INPUTS = ("api", "supabase", "packs", "evals")
WEB_INPUTS = ("web", "packs")
DIR_RE = re.compile(r"^(api|web)/(?:app/features|src/capabilities|e2e)/([a-z0-9_-]+)/")
TEST_RE = re.compile(r"^api/tests/[^/]+/test_([a-z0-9_]+)\.py$")
MIGRATION_RE = re.compile(r"^supabase/migrations/(?:.*/)?(\d\d)\d\d_")


def features(checkout: Checkout) -> list[str]:
    folder = checkout.root / "api" / "app" / "features"
    names = [p.name for p in folder.iterdir() if p.is_dir() and p.name[0] not in "._"] if folder.is_dir() else []
    return sorted(names, key=len, reverse=True)


def migration_owners(checkout: Checkout) -> dict[str, str]:
    """Which slice each migration range belongs to, from the paths in .claude/OWNERS.md."""
    try:
        rows = (checkout.root / ".claude" / "OWNERS.md").read_text().splitlines()
    except OSError:
        return {}
    found = {}
    for row in rows:
        prefix = re.search(r"/(\d\d)\?\?_", row)
        owner = re.search(r"\| ([a-z-]+)-owner \|\s*$", row)
        if prefix and owner:
            found[prefix.group(1)] = owner.group(1).replace("-", "_")
    return found


def targets(checkout: Checkout, files: set[str]) -> set[tuple[str, str]]:
    """The (side, slice) pairs whose tests cover the changed files."""
    names, owners = features(checkout), migration_owners(checkout)
    found = set()
    for rel in files:
        if rel.endswith(".md") or not rel.startswith(("api/", "web/", "supabase/", "packs/")):
            continue
        side = "web" if rel.startswith("web/") else "api"
        name = SHARED
        if m := DIR_RE.match(rel):
            name = m.group(2).replace("-", "_")
        elif m := TEST_RE.match(rel):
            name = next((f for f in names if m.group(1).startswith(f + "_")), SHARED)
        elif m := MIGRATION_RE.match(rel):
            name = owners.get(m.group(1), SHARED)
        found.add((side, name if name in names else SHARED))
    return found


def command(side: str, name: str) -> list[str]:
    if side == "api":
        return ["make", "-s", "guards"] if name == SHARED else ["make", "-s", "test-feature", f"F={name}"]
    folder = "src/foundation/guards" if name == SHARED else f"src/capabilities/{name.replace('_', '-')}"
    return ["pnpm", "vitest", "run", folder, "--passWithNoTests"]


def content_ids(checkout: Checkout) -> dict[str, str]:
    """One id per side for everything on disk that its tests can see, committed or not."""
    with tempfile.TemporaryDirectory() as tmp:
        index = os.path.join(tmp, "index")
        if (checkout.git_dir / "index").exists():
            shutil.copy(checkout.git_dir / "index", index)
        env = {**os.environ, "GIT_INDEX_FILE": index}
        checkout.git("add", "-A", env=env)
        tree = checkout.git("write-tree", env=env).strip()
    ids = dict(line.split("\t")[::-1] for line in checkout.git("ls-tree", tree).splitlines())
    return {side: "|".join(ids.get(n, "") for n in inputs)
            for side, inputs in (("api", API_INPUTS), ("web", WEB_INPUTS))}


def database_ports(checkout: Checkout) -> set[str]:
    """The ports the api tests would use: TEST_DATABASE_* if set, else this checkout's local Supabase."""
    urls = [os.environ.get(n, "") for n in ("TEST_DATABASE_ADMIN_URL", "TEST_DATABASE_URL", "TEST_DATABASE_URL_DIRECT")]
    ports = {m.group(1) for u in urls if (m := re.search(r":(\d+)/", u))}
    if not all(urls):
        try:
            config = (checkout.root / "supabase" / "config.toml").read_text()
        except OSError:
            config = ""
        section = re.search(r"^\[db\]\s*$(.*?)(?=^\[|\Z)", config, re.MULTILINE | re.DOTALL)
        port = re.search(r"^port\s*=\s*(\d+)", section.group(1), re.MULTILINE) if section else None
        ports.add(port.group(1) if port else "55322")
    return ports


def cannot_run(checkout: Checkout, side: str) -> str | None:
    if side == "web":
        return None if (checkout.root / "web" / "node_modules").is_dir() else "web/node_modules is not installed"
    clash = database_ports(checkout) & FOUNDERS_PORTS if sys.platform == "darwin" else set()
    return f"their database is on port {', '.join(sorted(clash))}, which is kept for the app" if clash else None


def run(checkout: Checkout, side: str, name: str, deadline: float) -> str | None:
    """The end of the output when the tests fail, or None when they pass."""
    try:
        proc = subprocess.run(command(side, name), cwd=checkout.root / side, capture_output=True, text=True,
                              check=False, timeout=max(1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return "The tests did not finish in time. Run them yourself."
    except OSError as exc:
        return f"The tests could not start: {exc.strerror}"
    return None if proc.returncode == 0 else "\n".join((proc.stdout + proc.stderr).splitlines()[-40:])


def check(checkout: Checkout, data: dict, only: str | None) -> tuple[list[str], list[str]]:
    """(problems for Claude, notes for the user) in one checkout."""
    if checkout.phase not in FROZEN_PHASES or checkout.busy():
        return [], []
    start = checkout.start()
    frozen = checkout.changed_frozen_tests(start)
    wanted = sorted(targets(checkout, checkout.dirty() | checkout.committed_since(start)))
    if only:
        wanted = [t for t in wanted if t[1] == only]
    if not wanted and not frozen:
        return [], []

    who = str(data.get("agent_id") or data.get("session_id") or "main")
    state = checkout.load("finish.json")
    passed = state.setdefault("passed", {})
    mine = state.setdefault("tries", {}).get(who, {})
    tries = mine.get("count", 0) if data.get("stop_hook_active") else 0
    ids = content_ids(checkout)
    now = [ids[side] for side in ("api", "web")]
    if tries and (tries >= MAX_TRIES or mine.get("content") == now):
        return [], [f"Tests were still failing in {checkout.root} when Claude stopped."]

    problems, notes = [], []
    if frozen:
        problems.append("Frozen tests were changed: " + ", ".join(sorted(frozen))
                        + ". Put them back, or explain to the user why a test is wrong.")
    deadline = time.monotonic() + TIME_LIMIT
    for side, name in wanted:
        if passed.get(f"{side}:{name}") == ids[side]:
            continue
        reason = cannot_run(checkout, side)
        if reason:
            notes.append(f"The {side} tests for {name} were not run at the end: {reason}.")
            continue
        failure = run(checkout, side, name, deadline)
        if failure is None:
            passed[f"{side}:{name}"] = ids[side]
        else:
            problems.append(f"{side} tests for {name} are failing in {checkout.root}:\n{failure}")
    state["tries"].pop(who, None)
    if problems:
        state["tries"][who] = {"count": tries + 1, "content": now}
    checkout.save("finish.json", state)
    return problems, notes


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    only = None
    if data.get("hook_event_name") == "SubagentStop":
        agent = str(data.get("agent_type") or "")
        if not agent.endswith("-owner"):
            return 0
        if agent not in ("slice-owner", "foundation-owner"):
            only = agent[: -len("-owner")].replace("-", "_")
    elif any(t.get("type") in ("subagent", "teammate", "workflow") for t in data.get("background_tasks") or []):
        return 0  # Claude is only waiting; the check runs when the work is done

    problems, notes = [], []
    for checkout in worked_in(data):
        found, said = check(checkout, data, only)
        problems += found
        notes += said
    if problems:
        print("\n\n".join(problems) + "\n\nFix the code, or if you cannot, stop and tell the user what is failing.",
              file=sys.stderr)
        return 2
    if notes:
        print(json.dumps({"systemMessage": " ".join(dict.fromkeys(notes))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
