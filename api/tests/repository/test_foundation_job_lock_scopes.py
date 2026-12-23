"""A job kind with a row in `app.job_lock_scopes` takes a narrower case lock than the other case jobs (U-050).

Kinds of one scope still run one at a time on a case; they no longer wait behind the case's other jobs."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.db import Database
from app.core.jobs import JobContext
from tests.support.db import scope_for
from tests.support.jobs import isolated_registry
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def _noop(ctx: JobContext) -> None:
    return None


def lock_of(admin: psycopg.Connection, job: uuid.UUID) -> str | None:
    row = admin.execute(
        "select lock from procrastinate.procrastinate_jobs where args ->> 'job_id' = %s", (str(job),)
    ).fetchone()
    assert row is not None
    lock: str | None = row[0]
    return lock


async def test_a_scoped_kind_locks_its_scope_and_the_others_keep_the_case_lock(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert)
    registry = isolated_registry()
    scope = f"zz_{uuid.uuid4().hex[:8]}"
    names = {name: f"{scope}_{name}" for name in ("letter", "scan", "bundle", "reader")}
    for name in ("letter", "scan", "bundle"):
        registry.kind(names[name])(_noop)
    registry.kind(names["reader"], changes_case=False)(_noop)
    for name in ("letter", "scan", "reader"):
        admin.execute("insert into app.job_lock_scopes (kind, scope) values (%s, 'documents')", (names[name],))

    async with api_db.request(scope_for(expert)) as conn:
        jobs = {name: await registry.enqueue(conn, case, kind) for name, kind in names.items()}

    assert lock_of(admin, jobs["letter"]) == lock_of(admin, jobs["scan"]) == f"case:{case}:documents"
    assert lock_of(admin, jobs["bundle"]) == f"case:{case}"
    assert lock_of(admin, jobs["reader"]) is None, "a job that only reads takes no lock"


def test_the_running_app_cannot_change_which_lock_a_kind_takes(api_dsn: str) -> None:
    with psycopg.connect(api_dsn) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("insert into app.job_lock_scopes (kind, scope) values ('zz_any', 'documents')")
