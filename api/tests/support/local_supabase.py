"""Which local Supabase the tests use: this checkout's own project, so parallel worktrees never share one.

`supabase status -o env` run in the checkout names its database (DB_URL); only when that fails do
the tests fall back to the default local port, but only in the main checkout: a linked git worktree
never shares the main checkout's database, so there it fails instead. TEST_DATABASE_* variables, when set,
always win.

Run in parallel (`pytest -n 4`, pytest-xdist) every worker has a database of its own, `test_gw0`, `test_gw1`
and so on, each a copy of the migrated `postgres` database made as the run starts (`clone_for_workers`) and
dropped as it ends. Tests marked `serial_db` need the real database (the Auth service writes only there) and
run in a second, ordinary run: `make -C api test-parallel` does both.
"""

from __future__ import annotations

import re
import subprocess
import time
import tomllib
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

DEFAULT_DB_PORT = "55322"
# The main checkout's app database and the founder's manual-testing database: a worktree whose
# config.toml keeps the main project id would otherwise be handed one of them by `supabase status`.
SHARED_DB_PORTS = frozenset({DEFAULT_DB_PORT, "56322"})
_DB_URL = re.compile(r'^DB_URL="?postgresql://[^@]+@[^:/]+:(\d+)/', re.MULTILINE)

# The local-only role passwords set in supabase/seed.sql; never real credentials.
_ROLES = {
    "TEST_DATABASE_ADMIN_URL": "postgres:postgres",
    "TEST_DATABASE_URL": "app_api:app_api_local",
    "TEST_DATABASE_URL_DIRECT": "app_worker:app_worker_local",
}


def db_port_from_status(status: str) -> str | None:
    match = _DB_URL.search(status)
    return match.group(1) if match else None


def is_linked_worktree(repo: Path) -> bool:
    """A linked worktree's `.git` is a file pointing at the main repository; a main checkout's is a directory."""
    return (repo / ".git").is_file()


def local_db_port(repo: Path, run: Callable[..., Any] = subprocess.run) -> str:
    port: str | None = None
    try:
        done = run(["supabase", "status", "-o", "env"], cwd=repo, capture_output=True, text=True, check=False)
        if done.returncode == 0:
            port = db_port_from_status(done.stdout or "")
    except OSError:
        pass
    linked = is_linked_worktree(repo)
    if port and not (linked and port in SHARED_DB_PORTS):
        return port
    if linked:
        raise RuntimeError(
            f"No local Supabase found for the worktree {repo}, and the default port ({DEFAULT_DB_PORT}) is the "
            "main checkout's database. Set TEST_DATABASE_ADMIN_URL, TEST_DATABASE_URL and "
            "TEST_DATABASE_URL_DIRECT, or start this worktree's own Supabase (`supabase start`)."
        )
    return DEFAULT_DB_PORT


def test_dsns(port: str, env: Mapping[str, str]) -> dict[str, str]:
    """The three test DSNs: from `env` where it names them, else the local roles on `port`."""
    return {name: env.get(name) or f"postgresql://{cred}@127.0.0.1:{port}/postgres" for name, cred in _ROLES.items()}


test_dsns.__test__ = False  # type: ignore[attr-defined]  # a helper, not a test, wherever it is imported


def worker_database(worker: str | None) -> str | None:
    """The database of an xdist worker (`gw3` -> `test_gw3`); None for the controller and for a run without xdist."""
    return f"test_{worker}" if worker and re.fullmatch(r"gw\d+", worker) else None


def in_database(dsn: str, database: str) -> str:
    """The same server, role and options, another database."""
    return urlunsplit(urlsplit(dsn)._replace(path=f"/{database}"))


def check_clone_source(repo: Path, admin_dsn: str, env: Mapping[str, str]) -> None:
    """Copying a database closes every connection to it for a moment: never the app or founder database.

    A GitHub runner's database is its own, whatever its port. Everywhere the database must be the one this
    checkout's config.toml describes, because the Auth service restarted afterwards is found there."""
    port = str(urlsplit(admin_dsn).port or "")
    own = str(_config(repo)["db"]["port"])
    if port != own:
        raise RuntimeError(f"TEST_DATABASE_ADMIN_URL is on port {port}, but supabase/config.toml says {own}.")
    if str(urlsplit(_superuser_dsn(admin_dsn, env)).port or "") != port:
        raise RuntimeError("TEST_DATABASE_SUPERUSER_URL is not on the same Supabase as TEST_DATABASE_ADMIN_URL.")
    if port in SHARED_DB_PORTS and env.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError(
            f"Port {port} is the app or founder database, so the tests will not copy it for a parallel run. "
            "Run in parallel from a worktree with its own Supabase, or run without `-n`."
        )


def _superuser_dsn(admin_dsn: str, env: Mapping[str, str]) -> str:
    """The local superuser, on a database that is never the one being copied or dropped (`template1`)."""
    parts = urlsplit(admin_dsn)
    return env.get("TEST_DATABASE_SUPERUSER_URL") or urlunsplit(
        parts._replace(netloc=f"supabase_admin:postgres@{parts.hostname}:{parts.port}", path="/template1")
    )


def clone_for_workers(repo: Path, admin_dsn: str, count: int, env: Mapping[str, str]) -> list[str]:
    """Make `test_gw0` .. `test_gw<count-1>` as copies of the database `admin_dsn` names; returns their names.

    `create database .. template` needs the source to have no connections, so for well under a second the
    source refuses new ones and the open ones are closed; the local services reconnect by themselves. That
    needs the local superuser (`supabase_admin`, the local-only password); TEST_DATABASE_SUPERUSER_URL
    overrides it. Settings kept per database (`alter database .. set`) are copied too."""
    import psycopg
    from psycopg import sql

    check_clone_source(repo, admin_dsn, env)
    source = urlsplit(admin_dsn).path.lstrip("/")
    # Postgres guesses hundreds of rows for an empty table that was never vacuumed, and autovacuum never visits
    # one. That guess (support_access_grants, custody_transfers) gives app.accessible_case_ids, which row-level
    # security calls on every read, a plan that works out access to every case in the database: some tests took
    # 40 times longer once a worker's database had a few hundred cases. The copies inherit what this records.
    with psycopg.connect(in_database(_superuser_dsn(admin_dsn, env), source), autocommit=True) as conn:
        conn.execute("vacuum analyze")
    names = [name for i in range(count) if (name := worker_database(f"gw{i}"))]
    with psycopg.connect(_superuser_dsn(admin_dsn, env), autocommit=True, connect_timeout=20) as conn:
        drop_worker_databases(conn, names)
        owner, oid = conn.execute(
            "select r.rolname, d.oid from pg_database d join pg_roles r on r.oid = d.datdba where d.datname = %s",
            (source,),
        ).fetchone() or (None, None)
        if owner is None:
            raise RuntimeError(f"no database named {source} to copy")
        settings = conn.execute(
            "select r.rolname, unnest(s.setconfig) from pg_db_role_setting s "
            "left join pg_roles r on r.oid = s.setrole where s.setdatabase = %s",
            (oid,),
        ).fetchall()
        src = sql.Identifier(source)
        conn.execute(sql.SQL("alter database {} with allow_connections false").format(src))
        try:
            conn.execute(
                "select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()",
                (source,),
            )
            for name in names:
                conn.execute(
                    sql.SQL("create database {} template {} owner {}").format(
                        sql.Identifier(name), src, sql.Identifier(owner)
                    )
                )
        finally:
            conn.execute(sql.SQL("alter database {} with allow_connections true").format(src))
        for name in names:
            for role, setting in settings:
                key, _, value = setting.partition("=")
                target = (
                    sql.SQL("alter role {} in database {}").format(sql.Identifier(role), sql.Identifier(name))
                    if role
                    else sql.SQL("alter database {}").format(sql.Identifier(name))
                )
                conn.execute(sql.SQL("{} set {} = {}").format(target, sql.Identifier(key), sql.Literal(value)))
    return names


def _config(repo: Path) -> dict[str, Any]:
    return tomllib.loads((repo / "supabase" / "config.toml").read_text())


def auth_container(repo: Path) -> str:
    return f"supabase_auth_{_config(repo)['project_id']}"


def restart_auth(
    repo: Path, run: Callable[..., Any] = subprocess.run, healthy: Callable[[], bool] | None = None, wait: float = 0.5
) -> None:
    """Restart the local Auth service and wait until it answers.

    Copying the database closes the connections the service keeps open, and it only finds out when it next uses
    one: each would fail one request (503 `auth_unavailable`) in some test. A fresh start holds none."""

    def answers() -> bool:
        try:
            url = f"http://127.0.0.1:{_config(repo)['api']['port']}/auth/v1/health"
            with urllib.request.urlopen(url, timeout=5) as response:
                return bool(response.status == 200)
        except OSError:  # not listening yet, or the gateway's 502
            return False

    run(["docker", "restart", auth_container(repo)], check=True, capture_output=True)
    for _ in range(60):
        if (healthy or answers)():
            return
        time.sleep(wait)
    raise RuntimeError("the local Auth service did not come back after its restart")


def drop_worker_databases(conn: Any, names: list[str]) -> None:
    from psycopg import sql

    for name in names:
        conn.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))


def drop_for_workers(admin_dsn: str, names: list[str], env: Mapping[str, str]) -> None:
    import psycopg

    with psycopg.connect(_superuser_dsn(admin_dsn, env), autocommit=True, connect_timeout=20) as conn:
        drop_worker_databases(conn, names)
