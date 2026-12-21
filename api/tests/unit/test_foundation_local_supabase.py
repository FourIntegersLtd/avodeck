"""Tests find their own checkout's local Supabase, so parallel worktrees never share a database.

- With no TEST_DATABASE_* variables, the test DSNs use the port of the checkout's own project
  (`supabase status -o env`, DB_URL); only if that fails do they fall back to the default port.
- scripts/check_red_green.py resets and tests each commit against the current checkout's project:
  it copies the checkout's supabase/config.toml (which may carry local port changes) into the
  temporary worktree and passes the checkout's database port to the tests it runs.
- Run in parallel (pytest-xdist), each worker has a database of its own, copied from the migrated one, so
  two tests running at once never see each other's rows. The copies are never made from a shared database.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

from tests.support.local_supabase import (
    DEFAULT_DB_PORT,
    SHARED_DB_PORTS,
    auth_container,
    check_clone_source,
    db_port_from_status,
    in_database,
    local_db_port,
    restart_auth,
    test_dsns,
    worker_database,
)

REPO = Path(__file__).resolve().parents[3]
STATUS = 'API_URL="http://127.0.0.1:58421"\nDB_URL="postgresql://postgres:postgres@127.0.0.1:58422/postgres"\n'


def runner(stdout: str, code: int = 0):  # type: ignore[no-untyped-def]
    def run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")

    return run


def failing(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
    raise FileNotFoundError("supabase")


def test_the_port_comes_from_the_status_db_url() -> None:
    assert db_port_from_status(STATUS) == "58422"
    assert db_port_from_status("API_URL=x\n") is None


def test_the_checkouts_own_port_is_used() -> None:
    assert local_db_port(REPO, run=runner(STATUS)) == "58422"


def checkout(tmp_path: Path, linked: bool) -> Path:
    """A main checkout has a `.git` directory; a linked worktree has a `.git` file."""
    if linked:
        (tmp_path / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n")
    else:
        (tmp_path / ".git").mkdir()
    return tmp_path


def test_the_default_port_only_when_status_fails_in_the_main_checkout(tmp_path: Path) -> None:
    main = checkout(tmp_path, linked=False)
    assert DEFAULT_DB_PORT == "55322"
    assert local_db_port(main, run=runner("", code=1)) == DEFAULT_DB_PORT
    assert local_db_port(main, run=failing) == DEFAULT_DB_PORT
    assert local_db_port(main, run=runner("API_URL=x\n")) == DEFAULT_DB_PORT


def test_a_linked_worktree_never_falls_back_to_the_main_checkouts_database(tmp_path: Path) -> None:
    worktree = checkout(tmp_path, linked=True)
    assert local_db_port(worktree, run=runner(STATUS)) == "58422"
    for run in (runner("", code=1), failing, runner("API_URL=x\n")):
        with pytest.raises(RuntimeError, match="TEST_DATABASE_"):
            local_db_port(worktree, run=run)


def test_a_linked_worktree_whose_status_names_the_main_or_founder_database_is_refused(tmp_path: Path) -> None:
    """A worktree whose config.toml keeps the main project id resolves to the main checkout's stack."""
    worktree = checkout(tmp_path, linked=True)
    for port in ("55322", "56322"):
        status = f'DB_URL="postgresql://postgres:postgres@127.0.0.1:{port}/postgres"\n'
        with pytest.raises(RuntimeError, match="TEST_DATABASE_"):
            local_db_port(worktree, run=runner(status))


def test_the_dsns_use_the_port_unless_the_environment_names_them() -> None:
    dsns = test_dsns("58422", env={})
    assert dsns == {
        "TEST_DATABASE_ADMIN_URL": "postgresql://postgres:postgres@127.0.0.1:58422/postgres",
        "TEST_DATABASE_URL": "postgresql://app_api:app_api_local@127.0.0.1:58422/postgres",
        "TEST_DATABASE_URL_DIRECT": "postgresql://app_worker:app_worker_local@127.0.0.1:58422/postgres",
    }
    named = test_dsns("58422", env={"TEST_DATABASE_URL": "postgresql://elsewhere"})
    assert named["TEST_DATABASE_URL"] == "postgresql://elsewhere"
    assert named["TEST_DATABASE_ADMIN_URL"].endswith(":58422/postgres")


def red_green() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_red_green", REPO / "scripts" / "check_red_green.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_red_green_copies_the_checkouts_supabase_config(tmp_path: Path) -> None:
    root, work = tmp_path / "root", tmp_path / "work"
    (root / "supabase").mkdir(parents=True)
    (work / "supabase").mkdir(parents=True)
    (root / "supabase" / "config.toml").write_text('project_id = "local-ports"\n')
    (work / "supabase" / "config.toml").write_text('project_id = "committed"\n')
    red_green().use_checkout_config(str(root), str(work))
    assert (work / "supabase" / "config.toml").read_text() == 'project_id = "local-ports"\n'


def test_red_green_passes_the_checkouts_database_to_the_tests() -> None:
    env = red_green().test_env(str(REPO), {"PACKS_DIR": "/elsewhere", "HOME": "/h"}, port="58422")
    assert "PACKS_DIR" not in env and env["HOME"] == "/h"
    assert env["TEST_DATABASE_ADMIN_URL"] == "postgresql://postgres:postgres@127.0.0.1:58422/postgres"
    assert env["TEST_DATABASE_URL"] == "postgresql://app_api:app_api_local@127.0.0.1:58422/postgres"
    assert env["TEST_DATABASE_URL_DIRECT"] == "postgresql://app_worker:app_worker_local@127.0.0.1:58422/postgres"


def test_each_parallel_worker_has_a_database_of_its_own() -> None:
    assert worker_database("gw0") == "test_gw0"
    assert worker_database("gw11") == "test_gw11"
    # the controller, and a run without xdist, stay on the migrated database
    assert worker_database("master") is None
    assert worker_database(None) is None


def test_a_dsn_is_pointed_at_another_database_and_keeps_everything_else() -> None:
    dsn = "postgresql://app_api:app_api_local@127.0.0.1:58422/postgres?sslmode=disable"
    assert in_database(dsn, "test_gw3") == "postgresql://app_api:app_api_local@127.0.0.1:58422/test_gw3?sslmode=disable"


def stack(tmp_path: Path, db_port: int, api_port: int = 57321) -> Path:
    """A checkout whose own Supabase listens on these ports."""
    (tmp_path / "supabase").mkdir(exist_ok=True)
    (tmp_path / "supabase" / "config.toml").write_text(
        f'project_id = "one-checkout"\n[api]\nport = {api_port}\n[db]\nport = {db_port}\n'
    )
    return tmp_path


def on_port(port: str | int) -> str:
    return f"postgresql://postgres:postgres@127.0.0.1:{port}/postgres"


def test_worker_databases_are_never_copied_from_a_shared_database(tmp_path: Path) -> None:
    # copying closes every connection to the source for a moment: never do that to the app or founder database
    for port in sorted(SHARED_DB_PORTS):
        repo = stack(tmp_path, int(port))
        for env in ({}, {"CI": "true"}):  # `CI=true` is easily set by hand; only a real runner is excused
            with pytest.raises(RuntimeError, match=port):
                check_clone_source(repo, on_port(port), env)
    check_clone_source(stack(tmp_path, 58422), on_port(58422), {})
    # a CI runner's database is its own, whatever its port
    check_clone_source(stack(tmp_path, 55322), on_port(DEFAULT_DB_PORT), {"GITHUB_ACTIONS": "true"})


def test_only_this_checkouts_own_supabase_is_copied(tmp_path: Path) -> None:
    """The Auth service restarted afterwards is the one named in config.toml: it must belong to the same Supabase."""
    repo = stack(tmp_path, 58422)
    with pytest.raises(RuntimeError, match="config.toml"):
        check_clone_source(repo, on_port(59999), {})
    with pytest.raises(RuntimeError, match="TEST_DATABASE_SUPERUSER_URL"):
        check_clone_source(repo, on_port(58422), {"TEST_DATABASE_SUPERUSER_URL": on_port(55322)})


def test_the_auth_service_is_restarted_after_a_copy_because_its_open_connections_were_closed(tmp_path: Path) -> None:
    """Each closed connection the service still holds would fail one sign-in, in whichever test came first."""
    stack(tmp_path, 58422)
    assert auth_container(tmp_path) == "supabase_auth_one-checkout"
    ran: list[list[str]] = []
    answers = iter([False, False, True])

    def run(cmd: list[str], **_: object) -> None:
        ran.append(cmd)

    restart_auth(tmp_path, run=run, healthy=lambda: next(answers), wait=0)
    assert ran == [["docker", "restart", "supabase_auth_one-checkout"]]
    with pytest.raises(RuntimeError, match="did not come back"):
        restart_auth(tmp_path, run=run, healthy=lambda: False, wait=0)
