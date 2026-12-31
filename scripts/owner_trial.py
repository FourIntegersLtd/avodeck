#!/usr/bin/env python3
"""Compare the slice's own owner agent with the general slice-owner on past work.

A task is a past test commit and the feat that answered it. The agent starts from the test commit, in a copy without
any later history, and has to make those tests pass. See docs/spikes/slice-owner-trial.md.

  owner_trial.py pick  [--per-slice N]   find tasks that need no database and prove each one (tests fail before the
                                         feat, pass at it); free, writes scripts/owner_trial_tasks.json
  owner_trial.py run --yes [--repeats 2] [--budget 5] [--only TASK]   PAID: every task with both agents
  owner_trial.py report                  the numbers side by side

Run it from a checkout that has api/.venv and web/node_modules, or point TRIAL_DEPS at one that does.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from check_red_green import changed_tests, git

ROOT = Path(__file__).resolve().parents[1]
DEPS = Path(os.environ.get("TRIAL_DEPS", ROOT))
TASKS = ROOT / "scripts" / "owner_trial_tasks.json"
OUT = Path(os.environ.get("TRIAL_OUT", Path.home() / ".cache" / "avodeck-owner-trial"))
SETUP = (".claude", "AGENTS.md", "CLAUDE.md", "api/AGENTS.md", "web/AGENTS.md")  # today's, for both agents
NO_DATABASE = "postgresql://none:none@127.0.0.1:1/none"  # nothing listens there: a trial never reaches a real one
GENERAL = "slice-owner"


def environment(folder: Path) -> dict[str, str]:
    keep = {k: v for k, v in os.environ.items() if k != "PACKS_DIR" and not k.startswith(("CLAUDE", "GIT_"))}
    names = ("TEST_DATABASE_ADMIN_URL", "TEST_DATABASE_URL", "TEST_DATABASE_URL_DIRECT")
    return {**keep, **dict.fromkeys(names, NO_DATABASE), "PYTHONPATH": str(folder / "api"),
            "PYTHONDONTWRITEBYTECODE": "1"}


def copy_of(sha: str, folder: Path, with_setup: bool = False) -> None:
    """The files of one commit as a new repository, so the answer is not in its history."""
    archive = subprocess.Popen(["git", "archive", sha], cwd=ROOT, stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(folder)], stdin=archive.stdout, check=True)
    if archive.wait() != 0:
        sys.exit(f"could not read commit {sha}")
    if with_setup:
        shutil.rmtree(folder / ".claude", ignore_errors=True)
        for name in SETUP:
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, folder / name, ignore=shutil.ignore_patterns("phase", "worktrees", "*.local.json"))
            elif source.exists():
                shutil.copyfile(source, folder / name)
        (folder / ".claude" / "phase").write_text("implement\n")
    (folder / "api" / ".venv").symlink_to(DEPS / "api" / ".venv")
    (folder / "web" / "node_modules").symlink_to(DEPS / "web" / "node_modules")
    (folder / ".git-exclude").write_text("/api/.venv\n/web/node_modules\n/.git-exclude\n/.claude/phase\n")
    for args in (["init", "-q", "-b", "trial"], ["config", "core.excludesFile", str(folder / ".git-exclude")],
                 ["config", "user.name", "trial"], ["config", "user.email", "trial@example.com"], ["add", "-A"],
                 ["commit", "-q", "--no-verify", "-m", "test: the tests to make pass"]):
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)


def tests_pass(folder: Path, tests: list[str]) -> bool:
    env = environment(folder)
    api = [t.removeprefix("api/") for t in tests if t.startswith("api/")]
    web = [t.removeprefix("web/") for t in tests if t.startswith("web/")]
    commands = []
    if api:
        commands.append(([str(DEPS / "api/.venv/bin/python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *api],
                         folder / "api"))
    if web:
        commands.append((["pnpm", "vitest", "run", *web], folder / "web"))
    try:
        return all(subprocess.run(c, cwd=cwd, env=env, capture_output=True, check=False, timeout=180).returncode == 0
                   for c, cwd in commands)
    except subprocess.TimeoutExpired:
        return False


def slices() -> dict[str, str]:
    """feature -> its own owner agent"""
    folder = ROOT / "api" / "app" / "features"
    return {p.name: p.name.replace("_", "-") + "-owner" for p in folder.iterdir() if (p / "__init__.py").exists()}


def candidates() -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    owners = slices()
    for line in git("log", "--no-merges", "--format=%H %P %s", "HEAD", cwd=str(ROOT)).splitlines():
        m = re.match(r"(\w{40}) (\w{40}) feat\(([\w-]+)\): (.+)", line)
        if not m:
            continue
        feat, parent, scope, title = m.groups()
        feature = scope.replace("-", "_")
        subject = git("log", "-1", "--format=%s", parent, cwd=str(ROOT))
        if feature not in owners or not subject.startswith("test"):
            continue
        tests = [t for t in changed_tests(parent) if not t.startswith("web/e2e/") and not t.endswith("conftest.py")
                 and Path(t).name.startswith("test_") | t.startswith("web/")]
        names = git("diff-tree", "--no-commit-id", "--name-only", "-r", feat, cwd=str(ROOT)).splitlines()
        code = [n for n in names if n.startswith((f"api/app/features/{feature}/", f"web/src/capabilities/{feature.replace('_', '-')}/"))
                and n not in tests]
        # The feat must be the slice's own code: other files (a migration, core) mean a database or an approval.
        others = [n for n in names if n not in code and n.startswith(("api/app/", "supabase/", "packs/", "web/src/foundation/"))]
        if tests and code and not others and not set(tests) & set(names):
            found.setdefault(feature, []).append({"id": f"{feature}-{feat[:8]}", "feature": feature, "title": title,
                                                  "test": parent, "feat": feat, "tests": tests, "files": len(code)})
    return found


def proven(task: dict[str, Any]) -> bool:
    results = []
    for sha in (task["feat"], task["test"]):
        with tempfile.TemporaryDirectory() as tmp:
            copy_of(sha, Path(tmp))
            results.append(tests_pass(Path(tmp), task["tests"]))
        if results == [False]:
            return False
    return results == [True, False]


def pick(args: argparse.Namespace) -> None:
    def for_slice(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        good: list[dict[str, Any]] = []
        for task in sorted(tasks, key=lambda t: -t["files"])[: args.tries]:
            if len(good) < args.per_slice and proven(task):
                good.append(task)
        return good

    found = candidates()
    print({k: len(v) for k, v in sorted(found.items())})
    with ThreadPoolExecutor(4) as pool:
        groups = list(pool.map(for_slice, [found[k] for k in sorted(found)]))
    # One from each slice first, then second ones, up to the number wanted.
    chosen = [g[i] for i in range(args.per_slice) for g in groups if len(g) > i][: args.total]
    TASKS.write_text(json.dumps(chosen, indent=2) + "\n")
    for t in chosen:
        print(f"{t['id']}  {t['files']} files  {t['title']}")


def run_one(task: dict[str, Any], agent: str, repeat: int, budget: float) -> dict[str, Any]:
    name = f"{task['id']}.{agent}.{repeat}"
    saved = OUT / f"{name}.json"
    if saved.exists():
        done: dict[str, Any] = json.loads(saved.read_text())
        return done
    prompt = (f"Work on the {task['feature']} slice. The last commit added failing tests: {', '.join(task['tests'])}. "
              f"Write the code that makes them pass: {task['title']}. The tests are frozen. No database is available and "
              "you must not start one or use Supabase, so check your work with the tests that run without it. "
              "Do not commit or push. Stop when these tests pass and the change is finished.")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        copy_of(task["test"], folder, with_setup=True)
        began = time.monotonic()
        proc = subprocess.run(
            ["claude", "-p", prompt, "--agent", agent, "--output-format", "json", "--max-budget-usd", str(budget),
             "--permission-mode", "acceptEdits", "--strict-mcp-config", "--allowedTools", "Bash", "Edit", "Write",
             "--disallowedTools", "Bash(supabase *)", "Bash(git push *)", "Bash(docker *)", "Bash(gh *)"],
            cwd=folder, env=environment(folder), capture_output=True, text=True, check=False)
        try:
            answer = json.loads(proc.stdout)
        except ValueError:
            answer = {"error": proc.stderr[-500:]}
        subprocess.run(["git", "add", "-A"], cwd=folder, check=True, capture_output=True)
        diff = git("diff", "--cached", "HEAD", cwd=str(folder))
        touched = git("diff", "--cached", "--name-only", "HEAD", cwd=str(folder)).splitlines()
        usage = answer.get("usage") or {}
        result = {"task": task["id"], "agent": agent, "repeat": repeat, "seconds": round(time.monotonic() - began),
                  "passed": tests_pass(folder, task["tests"]), "tests_untouched": not set(touched) & set(task["tests"]),
                  "files": touched, "cost": answer.get("total_cost_usd"), "turns": answer.get("num_turns"),
                  "tokens_in": sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                                "cache_creation_input_tokens")),
                  "tokens_out": usage.get("output_tokens"), "error": answer.get("error")}
    # The reviewer sees only a code, so it cannot tell which agent wrote what.
    result["review_as"] = hashlib.sha256(name.encode()).hexdigest()[:8]
    (OUT / "diffs").mkdir(exist_ok=True)
    (OUT / "diffs" / f"{task['id']}.{result['review_as']}.diff").write_text(diff + "\n")
    saved.write_text(json.dumps(result, indent=2))
    return result


def run(args: argparse.Namespace) -> None:
    tasks = [t for t in json.loads(TASKS.read_text()) if not args.only or t["id"] == args.only]
    jobs = [(t, a, r) for t in tasks for a in (slices()[t["feature"]], GENERAL) for r in range(1, args.repeats + 1)]
    if not args.yes:
        sys.exit(f"This starts {len(jobs)} paid agent runs, at most ${len(jobs) * args.budget:.0f}. Add --yes to start.")
    OUT.mkdir(parents=True, exist_ok=True)
    random.Random(1).shuffle(jobs)
    with ThreadPoolExecutor(args.parallel) as pool:
        for r in pool.map(lambda j: run_one(j[0], j[1], j[2], args.budget), jobs):
            print(f"{r['task']} {r['agent']} #{r['repeat']}: {'pass' if r['passed'] else 'FAIL'} ${r['cost'] or 0:.2f}")
    report(args)


def report(_: argparse.Namespace) -> None:
    results = [json.loads(p.read_text()) for p in sorted(OUT.glob("*.json"))]
    for label, group in (("own owner", [r for r in results if r["agent"] != GENERAL]),
                         (GENERAL, [r for r in results if r["agent"] == GENERAL])):
        if group:
            costs = [r["cost"] or 0 for r in group]
            print(f"{label}: {sum(r['passed'] and r['tests_untouched'] for r in group)}/{len(group)} pass with tests "
                  f"untouched; ${statistics.mean(costs):.2f} a run (${sum(costs):.2f} in all); median "
                  f"{statistics.median(r['seconds'] for r in group) / 60:.1f} min, "
                  f"{statistics.median(r['tokens_in'] for r in group):,.0f} tokens read")
    print(f"Diffs for a blind review: {OUT / 'diffs'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("pick")
    p.add_argument("--per-slice", type=int, default=2)
    p.add_argument("--total", type=int, default=10)
    p.add_argument("--tries", type=int, default=6)
    p.set_defaults(do=pick)
    p = commands.add_parser("run")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--repeats", type=int, default=2)
    p.add_argument("--budget", type=float, default=5)
    p.add_argument("--parallel", type=int, default=2)
    p.add_argument("--only")
    p.set_defaults(do=run)
    commands.add_parser("report").set_defaults(do=report)
    args = parser.parse_args()
    args.do(args)


if __name__ == "__main__":
    main()
