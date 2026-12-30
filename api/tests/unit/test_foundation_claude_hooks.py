"""The Claude hooks in .claude/hooks: frozen tests however they are edited, and one check when the work ends."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
HOOKS = REPO / ".claude" / "hooks"
TEST_FILE = "api/tests/unit/test_reader_pages.py"
GUARD_FILE = "api/tests/guards/test_rule.py"
CODE_FILE = "api/app/features/reader/service.py"
WEB_FILE = "web/src/capabilities/reader/Page.tsx"
SAFE_PORT = "57322"


class Checkout:
    """A small git repository with stand-ins for `make` targets and pnpm that write down what was run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root.parent / "bin"
        self.log = root.parent / "ran.txt"
        self.fail = root.parent / "fail"
        self.bin.mkdir()
        self.log.touch()
        for rel in (TEST_FILE, GUARD_FILE, CODE_FILE, WEB_FILE, "api/app/features/close/service.py"):
            self.write(rel, "one\n")
        body = f'\t@echo "$@ $(F)" >> {self.log}; test ! -e {self.fail}\n'
        self.write("api/Makefile", f"test-feature:\n{body}guards:\n{body}")
        self.write("supabase/config.toml", f'project_id = "x"\n[api]\nport = 1\n[db]\nport = {SAFE_PORT}\n')
        self.write(".gitignore", ".claude/phase\n")
        self.write(".claude/OWNERS.md", (REPO / ".claude" / "OWNERS.md").read_text())
        pnpm = self.bin / "pnpm"
        pnpm.write_text(f'#!/bin/sh\necho "pnpm $*" >> {self.log}; test ! -e {self.fail}\n')
        pnpm.chmod(0o755)
        (root / "web" / "node_modules").mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.commit("chore: start")

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def hook(self, name: str, **event: Any) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TEST_DATABASE", "GIT_", "MAKE"))}
        env |= {"CLAUDE_PROJECT_DIR": str(self.root), "PATH": f"{self.bin}:{os.environ['PATH']}"}
        return subprocess.run(
            [sys.executable, str(HOOKS / name)],
            input=json.dumps({"cwd": str(self.root), **event}),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def after_bash(self) -> subprocess.CompletedProcess[str]:
        return self.hook(
            "guard_tests.py", hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": "anything"}
        )

    def before_edit(self, rel: str) -> subprocess.CompletedProcess[str]:
        return self.hook(
            "guard_tests.py",
            hook_event_name="PreToolUse",
            tool_name="Edit",
            tool_input={"file_path": str(self.root / rel)},
        )

    def stop(self, **event: Any) -> subprocess.CompletedProcess[str]:
        return self.hook("finish_check.py", **{"hook_event_name": "Stop", "stop_hook_active": False, **event})

    def phase(self, name: str) -> None:
        """What `echo <name> > .claude/phase` in Bash does, with the hook that follows it."""
        self.write(".claude/phase", name + "\n")
        self.after_bash()

    def ran(self) -> list[str]:
        return [line.strip() for line in self.log.read_text().splitlines()]


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    root = tmp_path / "repo"
    root.mkdir()
    return Checkout(root)


# --- Frozen tests


@pytest.mark.parametrize("phase", ["implement", "refactor"])
def test_an_edit_to_a_test_is_blocked_while_tests_are_frozen(checkout: Checkout, phase: str) -> None:
    checkout.phase(phase)
    assert checkout.before_edit(TEST_FILE).returncode == 2
    assert checkout.before_edit(CODE_FILE).returncode == 0


def test_a_rule_test_is_blocked_in_every_phase_but_red(checkout: Checkout) -> None:
    checkout.phase("idle")
    assert checkout.before_edit(GUARD_FILE).returncode == 2
    checkout.phase("red")
    assert checkout.before_edit(GUARD_FILE).returncode == 0


def test_a_test_changed_through_bash_is_reported_once(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write(TEST_FILE, "weaker\n")
    first = checkout.after_bash()
    assert first.returncode == 2
    assert TEST_FILE in first.stderr
    assert checkout.after_bash().returncode == 0
    checkout.write(TEST_FILE, "weaker still\n")
    assert checkout.after_bash().returncode == 2


@pytest.mark.parametrize("how", ["new", "deleted", "committed"])
def test_other_ways_to_change_a_test_through_bash_are_reported(checkout: Checkout, how: str) -> None:
    checkout.phase("implement")
    if how == "new":
        checkout.write("api/tests/unit/test_reader_new.py", "x\n")
    elif how == "deleted":
        (checkout.root / TEST_FILE).unlink()
    else:
        checkout.write(TEST_FILE, "weaker\n")
        checkout.commit("feat(reader): sneaks in a test change")
    assert checkout.after_bash().returncode == 2


def test_code_and_red_phase_tests_changed_through_bash_are_fine(checkout: Checkout) -> None:
    checkout.phase("red")
    checkout.write(TEST_FILE, "a failing test\n")
    checkout.write(GUARD_FILE, "a stronger rule\n")
    assert checkout.after_bash().returncode == 0
    checkout.phase("implement")  # the red tests are not committed yet: they are the frozen version
    checkout.write(CODE_FILE, "two\n")
    assert checkout.after_bash().returncode == 0


def test_a_rule_test_changed_through_bash_is_reported_when_idle(checkout: Checkout) -> None:
    checkout.phase("idle")
    checkout.write(TEST_FILE, "allowed when idle\n")
    assert checkout.after_bash().returncode == 0
    checkout.write(GUARD_FILE, "weaker\n")
    assert checkout.after_bash().returncode == 2


def test_moving_from_implement_to_refactor_does_not_accept_a_changed_test(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    checkout.write(TEST_FILE, "weaker\n")
    checkout.phase("refactor")
    done = checkout.stop()
    assert done.returncode == 2
    assert TEST_FILE in done.stderr


def test_tests_that_arrive_by_merging_another_branch_are_not_reported(checkout: Checkout) -> None:
    checkout.git("checkout", "-q", "-b", "other")
    checkout.write(TEST_FILE, "changed on the other branch\n")
    checkout.commit("test(reader): other")
    checkout.git("checkout", "-q", "main")
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    checkout.commit("feat(reader): two")
    checkout.git("merge", "-q", "--no-ff", "-m", "Merge other", "other")
    assert checkout.after_bash().returncode == 0


def test_another_worktree_of_the_repository_uses_its_own_phase(checkout: Checkout) -> None:
    checkout.phase("idle")
    other = checkout.root.parent / "other"
    checkout.git("worktree", "add", "-q", "-b", "slice", str(other))
    (other / ".claude" / "phase").write_text("implement\n")
    done = checkout.hook(
        "guard_tests.py",
        hook_event_name="PreToolUse",
        tool_name="Edit",
        tool_input={"file_path": str(other / TEST_FILE)},
    )
    assert done.returncode == 2


# --- One check at the end


def test_nothing_runs_at_the_end_unless_code_changed_in_a_frozen_phase(checkout: Checkout) -> None:
    checkout.phase("idle")
    checkout.write(CODE_FILE, "two\n")
    assert checkout.stop().returncode == 0
    checkout.git("checkout", "-q", "--", CODE_FILE)
    checkout.phase("implement")
    assert checkout.stop().returncode == 0
    checkout.write("docs/notes.md", "words\n")
    assert checkout.stop().returncode == 0
    assert checkout.ran() == []


def test_the_changed_slices_are_tested_once_on_the_side_that_changed(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    checkout.write("supabase/migrations/0801_close_x.sql", "select 1;\n")
    assert checkout.stop().returncode == 0
    assert checkout.ran() == ["test-feature close", "test-feature reader"]
    checkout.commit("feat(reader): two")  # the same content, now committed
    assert checkout.stop().returncode == 0
    assert len(checkout.ran()) == 2
    checkout.write(WEB_FILE, "two\n")
    assert checkout.stop().returncode == 0
    assert checkout.ran()[-1] == "pnpm vitest run src/capabilities/reader --passWithNoTests"


def test_a_shared_file_runs_the_rule_tests(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write("api/app/core/packs.py", "x\n")
    assert checkout.stop().returncode == 0
    assert checkout.ran() == ["guards"]


def test_failing_tests_send_claude_back_but_never_for_ever(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.fail.touch()
    checkout.write(CODE_FILE, "broken\n")
    assert checkout.stop().returncode == 2
    again = checkout.stop(stop_hook_active=True)  # nothing changed since: Claude has stopped to explain
    assert again.returncode == 0
    assert "failing" in json.loads(again.stdout)["systemMessage"]
    assert checkout.stop().returncode == 2
    codes = []
    for n in range(5):
        checkout.write(CODE_FILE, f"broken {n}\n")
        codes.append(checkout.stop(stop_hook_active=True).returncode)
    assert codes == [2, 2, 0, 0, 0]
    checkout.fail.unlink()
    assert checkout.stop(stop_hook_active=True).returncode == 0


def test_an_owner_agent_is_checked_on_its_own_slice_only(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    checkout.write("api/app/features/close/service.py", "two\n")
    ended = {"hook_event_name": "SubagentStop", "agent_id": "a1"}
    assert checkout.stop(**ended, agent_type="reviewer").returncode == 0
    assert checkout.ran() == []
    assert checkout.stop(**ended, agent_type="close-owner").returncode == 0
    assert checkout.ran() == ["test-feature close"]
    assert checkout.stop(**ended, agent_type="slice-owner").returncode == 0
    assert checkout.ran() == ["test-feature close", "test-feature reader"]


def test_the_check_waits_while_an_agent_is_still_working(checkout: Checkout) -> None:
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    assert checkout.stop(background_tasks=[{"type": "subagent", "status": "running"}]).returncode == 0
    assert checkout.ran() == []


@pytest.mark.skipif(sys.platform != "darwin", reason="the protected databases are on the founder's Mac")
@pytest.mark.parametrize("port", ["55322", "56322"])
def test_api_tests_never_run_against_the_founders_databases(checkout: Checkout, port: str) -> None:
    config = (checkout.root / "supabase" / "config.toml").read_text().replace(SAFE_PORT, port)
    checkout.write("supabase/config.toml", config)
    checkout.commit("chore: port")
    checkout.phase("implement")
    checkout.write(CODE_FILE, "two\n")
    done = checkout.stop()
    assert done.returncode == 0
    assert checkout.ran() == []
    assert port in json.loads(done.stdout)["systemMessage"]


# --- The set-up agrees with itself


def _agents() -> dict[str, str]:
    return {p.stem: p.read_text() for p in sorted((REPO / ".claude" / "agents").glob("*-owner.md"))}


def test_every_hook_in_settings_exists_and_covers_bash_and_the_end() -> None:
    hooks = json.loads((REPO / ".claude" / "settings.json").read_text())["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    named = {m for c in commands for m in re.findall(r"\.claude/hooks/(\w+\.py)", c)}
    assert named == {"guard_tests.py", "finish_check.py"}
    assert all((HOOKS / name).is_file() for name in named)
    assert any("Bash" in g["matcher"] for g in hooks["PostToolUse"])
    assert {"Stop", "SubagentStop"} <= set(hooks)
    assert "UserPromptSubmit" not in hooks


def test_every_owner_agent_has_a_tool_list_and_an_owned_slice() -> None:
    owners = (REPO / ".claude" / "OWNERS.md").read_text()
    agents = _agents()
    assert len(agents) == 12
    for name, text in agents.items():
        front = text.split("---")[1]
        assert re.search(r"^tools: .*\bBash\b", front, re.MULTILINE), name
        assert name == "slice-owner" or f"| {name} |" in owners, name


def test_no_document_names_the_removed_route_hint() -> None:
    files = [REPO / n for n in ("AGENTS.md", "README.md", "Makefile", "api/AGENTS.md", ".claude/OWNERS.md")]
    for path in files:
        assert not re.search(r"route_hint|routes\.json|ROUTE_HINT|run_slice_tests", path.read_text()), path
    assert shutil.which("git")
