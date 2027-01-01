"""The Antigravity hooks in .agents: the same scripts as Claude's, spoken to in Antigravity's words."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_foundation_claude_hooks import CODE_FILE, GUARD_FILE, REPO, TEST_FILE, WEB_FILE, Checkout

ADAPTER = ".agents/hooks/antigravity.py"


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    root = tmp_path / "repo"
    root.mkdir()
    repo = Checkout(root)
    for folder in (".claude/hooks", ".agents/hooks"):
        shutil.copytree(REPO / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    repo.commit("chore: hooks")
    return repo


def hook(repo: Checkout, event: str, payload: Any = None, **data: Any) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TEST_DATABASE", "GIT_", "MAKE", "CLAUDE_"))}
    env |= {"PATH": f"{repo.bin}:{os.environ['PATH']}", "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, str(repo.root / ADAPTER), event],
        input=payload if payload is not None else json.dumps({"cwd": str(repo.root), "conversationId": "c1", **data}),
        cwd=repo.root / ".agents",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr  # Antigravity ignores a hook that fails, so it must always answer
    answer: dict[str, Any] = json.loads(proc.stdout)
    return answer


def edit(repo: Checkout, event: str, rel: str, tool: str = "edit_file") -> dict[str, Any]:
    return hook(repo, event, toolCall={"name": tool, "args": {"Path": str(repo.root / rel)}})


def shell(repo: Checkout) -> dict[str, Any]:
    return hook(repo, "post", toolCall={"name": "run_command", "args": {"CommandLine": "anything"}})


def stop(repo: Checkout, again: bool = False) -> dict[str, Any]:
    return hook(repo, "stop", continuationActive=again)


def phase(repo: Checkout, name: str) -> None:
    repo.write(".claude/phase", name + "\n")
    shell(repo)


@pytest.mark.parametrize("tool", ["edit_file", "write_file"])
@pytest.mark.parametrize("rel", [TEST_FILE, GUARD_FILE])
def test_a_frozen_test_cannot_be_edited(checkout: Checkout, tool: str, rel: str) -> None:
    phase(checkout, "implement")

    answer = edit(checkout, "pre", rel, tool)

    assert answer["decision"] == "deny"
    assert rel in answer["reason"]


@pytest.mark.parametrize(("name", "rel"), [("implement", CODE_FILE), ("red", TEST_FILE), ("idle", TEST_FILE)])
def test_other_edits_are_left_to_antigravity(checkout: Checkout, name: str, rel: str) -> None:
    phase(checkout, name)

    assert edit(checkout, "pre", rel) == {}


@pytest.mark.parametrize("payload", ["not json", "[]", "{}", '{"toolCall": {"args": {"File": "a"}}}'])
def test_an_edit_the_hook_cannot_read_is_refused(checkout: Checkout, payload: str) -> None:
    assert hook(checkout, "pre", payload)["decision"] == "deny"


def test_a_broken_check_refuses_the_edit(checkout: Checkout) -> None:
    (checkout.root / ".claude" / "hooks" / "guard_tests.py").write_text("raise SystemExit(1)\n")

    assert edit(checkout, "pre", CODE_FILE)["decision"] == "deny"


@pytest.mark.parametrize("name", ["implement", "refactor"])
def test_a_test_changed_through_the_shell_sends_the_agent_back(checkout: Checkout, name: str) -> None:
    phase(checkout, name)
    checkout.write(TEST_FILE, "two\n")
    assert shell(checkout) == {}

    answer = stop(checkout)

    assert answer["decision"] == "continue"
    assert TEST_FILE in answer["reason"]


def test_failing_tests_send_the_agent_back_but_not_for_ever(checkout: Checkout) -> None:
    phase(checkout, "implement")
    checkout.write(WEB_FILE, "two\n")
    checkout.fail.touch()

    answer = stop(checkout)

    assert answer["decision"] == "continue"
    assert "web tests for reader are failing" in answer["reason"]
    assert stop(checkout, again=True) == {}


def test_passing_tests_let_the_agent_stop(checkout: Checkout) -> None:
    phase(checkout, "implement")
    checkout.write(CODE_FILE, "two\n")

    assert stop(checkout) == {}
    assert checkout.ran() == ["test-feature reader"]


@pytest.mark.parametrize(("again", "expected"), [(False, "continue"), (True, None)])
def test_a_broken_check_at_the_end_is_said_once(checkout: Checkout, again: bool, expected: str | None) -> None:
    (checkout.root / ".claude" / "hooks" / "finish_check.py").write_text("raise SystemExit(1)\n")

    assert stop(checkout, again).get("decision") == expected


@pytest.mark.parametrize(("name", "rel", "later"), [("idle", GUARD_FILE, "idle"), ("implement", TEST_FILE, "idle")])
def test_a_change_seen_after_a_command_is_said_at_the_end_whatever_the_phase(
    checkout: Checkout, name: str, rel: str, later: str
) -> None:
    phase(checkout, name)
    checkout.write(rel, "two\n")
    shell(checkout)
    phase(checkout, later)

    answer = stop(checkout)

    assert answer["decision"] == "continue"
    assert rel in answer["reason"]
    assert stop(checkout, again=True) == {}


def test_tests_that_were_not_run_are_said_once(checkout: Checkout) -> None:
    shutil.rmtree(checkout.root / "web" / "node_modules")
    phase(checkout, "implement")
    checkout.write(WEB_FILE, "two\n")

    answer = stop(checkout)

    assert answer["decision"] == "continue"
    assert "not run" in answer["reason"]
    assert stop(checkout, again=True) == {}


def test_a_worktree_is_checked_at_the_end_even_if_nothing_is_heard_after_the_edit(checkout: Checkout) -> None:
    other = checkout.root.parent / "other"
    checkout.git("worktree", "add", "-q", str(other), "-b", "side")
    (other / ".claude" / "phase").write_text("implement\n")
    (other / "web" / "node_modules").mkdir()  # not in git, so a new worktree has none
    assert hook(checkout, "pre", toolCall={"name": "edit_file", "args": {"Path": str(other / WEB_FILE)}}) == {}
    (other / WEB_FILE).write_text("two\n")

    stop(checkout)

    assert checkout.ran() == ["pnpm vitest run src/capabilities/reader --passWithNoTests"]


def test_a_command_is_never_refused(checkout: Checkout) -> None:
    (checkout.root / ".claude" / "hooks" / "guard_tests.py").write_text("raise SystemExit(1)\n")

    assert hook(checkout, "pre", toolCall={"name": "run_command", "args": {"CommandLine": "ls"}}) == {}


def test_a_missing_check_does_not_keep_the_agent_going_for_ever(checkout: Checkout) -> None:
    (checkout.root / ".claude" / "hooks" / "finish_check.py").unlink()

    assert stop(checkout)["decision"] == "continue"
    assert stop(checkout, again=True) == {}


def test_the_configured_commands_answer_from_the_agents_folder(checkout: Checkout) -> None:
    (group,) = json.loads((REPO / ".agents" / "hooks.json").read_text()).values()
    pre, post = group["PreToolUse"][0], group["PostToolUse"][0]
    assert pre["matcher"] == "write_file|edit_file"  # an answer here approves the tool, so never for commands
    assert post["matcher"] == "write_file|edit_file|run_command"
    assert group["Stop"][0]["timeout"] == 600

    for handler in (*pre["hooks"], *post["hooks"], *group["Stop"]):
        proc = subprocess.run(
            handler["command"],
            shell=True,
            cwd=checkout.root / ".agents",
            input="{}",
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        json.loads(proc.stdout)


@pytest.mark.parametrize(
    "ending", [{"terminationReason": "USER_CANCELED"}, {"terminationReason": "ERROR"}, {"fullyIdle": False}]
)
def test_an_agent_that_was_stopped_or_is_still_busy_is_left_alone(checkout: Checkout, ending: dict[str, Any]) -> None:
    phase(checkout, "implement")
    checkout.write(WEB_FILE, "two\n")
    checkout.fail.touch()

    assert hook(checkout, "stop", continuationActive=False, **ending) == {}
    assert checkout.ran() == []
    assert hook(checkout, "stop", terminationReason="NO_TOOL_CALL", fullyIdle=True)["decision"] == "continue"


def test_an_edit_outside_the_workspace_is_left_to_the_user(checkout: Checkout) -> None:
    outside = checkout.root.parent / "elsewhere.txt"
    call = {"name": "write_file", "args": {"Path": str(outside)}}

    assert hook(checkout, "pre", toolCall=call, workspacePaths=[str(checkout.root)]) == {"decision": "ask"}


def test_an_unreadable_tool_call_is_still_answered(checkout: Checkout) -> None:
    assert hook(checkout, "pre", '{"toolCall": "x"}')["decision"] == "deny"
