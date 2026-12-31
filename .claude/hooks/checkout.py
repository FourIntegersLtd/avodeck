"""What the hooks share: which checkout is being worked in, its phase, and what changed in it.

The phase is set by the tdd-feature skill in .claude/phase (red | implement | refactor | idle). What a hook
remembers is kept in the checkout's own git folder, so it is never committed and worktrees do not mix.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

FROZEN_PHASES = ("implement", "refactor")
PROTECTED_ALWAYS = ("api/tests/guards/", "web/src/foundation/guards/")
ABSENT = "absent"
_CD_RE = re.compile(r"""(?:\bcd|\s-C)\s+(?:"([^"]+)"|'([^']+)'|([^\s;&|"']+))""")


def is_test_path(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return (
        "tests" in parts
        or name.startswith("test_")
        or name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
        or ("/expected/" in rel and rel.startswith("evals/"))
    )


def is_rule_test(rel: str) -> bool:
    return rel.startswith(PROTECTED_ALWAYS)


def is_frozen(rel: str, phase: str) -> bool:
    """Rule tests change only in the red phase; every other test is frozen while code is written."""
    return phase != "red" and (is_rule_test(rel) or (phase in FROZEN_PHASES and is_test_path(rel)))


def _run_git(folder: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False, **kwargs)


class Checkout:
    def __init__(self, root: Path) -> None:
        self.root = root
        phase_file = root / ".claude" / "phase"
        self.phase = phase_file.read_text().strip() if phase_file.exists() else "idle"
        self.git_dir = Path(self.git("rev-parse", "--absolute-git-dir").strip())
        self.state_dir = self.git_dir / "claude-hooks"

    def git(self, *args: str, **kwargs) -> str:
        return _run_git(self.root, *args, **kwargs).stdout

    def load(self, name: str) -> dict:
        try:
            return json.loads((self.state_dir / name).read_text())
        except (OSError, ValueError):
            return {}

    def save(self, name: str, value: dict) -> None:
        self.state_dir.mkdir(exist_ok=True)
        tmp = self.state_dir / f"{name}.{os.getpid()}"
        tmp.write_text(json.dumps(value))
        tmp.replace(self.state_dir / name)

    def dirty(self) -> set[str]:
        out = self.git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all")
        return {entry[3:] for entry in out.split("\0") if entry}

    def _reflog(self) -> list[str]:
        try:
            return (self.git_dir / "logs" / "HEAD").read_text(errors="replace").splitlines()
        except OSError:
            return []

    def committed_since(self, start: dict) -> set[str]:
        """Files in the commits made here since `start`; not what a merge, rebase or pull brought in."""
        files: set[str] = set()
        for line in self._reflog()[start.get("reflog", 0):]:
            ids, _, message = line.partition("\t")
            if message.startswith("commit") and not message.startswith("commit (merge)"):
                names = self.git("diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", ids.split()[1])
                files.update(n for n in names.split("\0") if n)
        return files

    def blobs(self, paths: set[str]) -> dict[str, str]:
        """The content id of each file as it is on disk."""
        found = sorted(p for p in paths if (self.root / p).is_file())
        ids = self.git("hash-object", "--stdin-paths", input="\n".join(found)).split() if found else []
        return {**dict.fromkeys(paths, ABSENT), **dict(zip(found, ids))}

    def blobs_at(self, commit: str, paths: set[str]) -> dict[str, str]:
        result = dict.fromkeys(paths, ABSENT)
        if commit and paths:
            for entry in self.git("ls-tree", "-r", "-z", commit, "--", *sorted(paths)).split("\0"):
                meta, _, name = entry.partition("\t")
                if name:
                    result[name] = meta.split()[2]
        return result

    def busy(self) -> bool:
        """A merge, rebase or cherry-pick is under way: the changed files are not this session's edits."""
        return any((self.git_dir / n).exists()
                   for n in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"))

    def start(self) -> dict:
        """Where the current stretch of work began. Moving on from red or idle, or to another branch, starts a new
        one, and the tests as they are then become the frozen version."""
        state = self.load("frozen.json")
        branch = self.git("symbolic-ref", "-q", "HEAD").strip()
        old = state.get("phase")
        new_stretch = (
            old is None
            or (old != self.phase and old not in FROZEN_PHASES)
            or (old in FROZEN_PHASES and self.phase == "red")
            or state.get("branch") != branch
            or state.get("reflog", 0) > len(self._reflog())
        )
        if new_stretch:
            tests = {p for p in self.dirty() if is_test_path(p) or is_rule_test(p)}
            state = {"branch": branch, "head": self.git("rev-parse", "-q", "--verify", "HEAD").strip(),
                     "reflog": len(self._reflog()), "tests": self.blobs(tests), "reported": {}}
        if new_stretch or old != self.phase:
            state["phase"] = self.phase
            self.save("frozen.json", state)
        return state

    def changed_frozen_tests(self, start: dict) -> dict[str, str]:
        """Frozen tests that are no longer as they were at `start`, however they were changed."""
        if self.phase == "red" or self.busy():
            return {}
        committed = self.committed_since(start)
        paths = {p for p in self.dirty() | committed | set(start["tests"]) if is_frozen(p, self.phase)}
        if not paths:
            return {}
        expected = {
            **self.blobs_at("HEAD", paths - committed),
            **self.blobs_at(start["head"], paths & committed),
            **{p: blob for p, blob in start["tests"].items() if p in paths},
        }
        return {p: blob for p, blob in self.blobs(paths).items() if blob != expected[p]}


def _toplevel(path: Path) -> Path | None:
    while not path.is_dir():
        if path == path.parent:
            return None
        path = path.parent
    top = _run_git(path, "rev-parse", "--show-toplevel").stdout.strip()
    return Path(top) if top else None


def _common_dir(root: Path) -> str:
    return os.path.realpath(root / _run_git(root, "rev-parse", "--git-common-dir").stdout.strip())


def project() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()


def checkout_of(path: Path) -> Checkout | None:
    """The checkout a path is in, if it is this repository's (the main folder or any worktree of it)."""
    top = _toplevel(path.resolve())
    if top is None or (top != project() and _common_dir(top) != _common_dir(project())):
        return None
    return Checkout(top)


def _session_file(data: dict) -> Path:
    name = re.sub(r"[^A-Za-z0-9-]", "", str(data.get("session_id") or "none"))
    return Path(_common_dir(project())) / "claude-hooks-sessions" / name


def worked_in(data: dict) -> list[Checkout]:
    """The checkouts this session works in: its folder, the ones a command moves into, and those seen before."""
    cwd = Path(data.get("cwd") or project())
    folders = {project(), cwd}
    tool_input = data.get("tool_input") or {}
    for match in _CD_RE.finditer(str(tool_input.get("command") or "")):
        folders.add(cwd / os.path.expanduser(next(g for g in match.groups() if g)))
    if tool_input.get("file_path"):
        folders.add(cwd / tool_input["file_path"])
    record = _session_file(data)
    seen = set(record.read_text().splitlines()) if record.exists() else set()
    folders |= {Path(p) for p in seen if Path(p).is_dir()}
    found = {c.root: c for c in map(checkout_of, folders) if c}
    roots = {str(r) for r in found}
    if roots - seen:
        record.parent.mkdir(exist_ok=True)
        record.write_text("\n".join(sorted(roots | seen)) + "\n")
    return [found[root] for root in sorted(found)]
