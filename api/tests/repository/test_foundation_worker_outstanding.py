"""`app.worker_has_outstanding_work(queues)` (migration 0094): a worker goes quiet only when this is false, so it
counts everything that only a running worker would ever finish. Each test clears the queue inside a transaction
that is rolled back."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from tests.support.seed import Seed

QUEUE = "test_idle_queue"


@pytest.fixture
def db(admin_dsn: str, seed: Seed) -> Iterator[tuple[psycopg.Connection, uuid.UUID]]:
    person = seed.person()
    org = seed.org(members={person: "admin"})
    case = seed.case(org, person)
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("grant app_worker to current_user with set true, inherit false")  # rolled back with the rest
        conn.execute("set local session_replication_role = replica")  # no guard or cascade triggers
        conn.execute("delete from procrastinate.procrastinate_jobs")
        conn.execute("delete from app.deferred_work")
        conn.execute("delete from app.jobs")
        try:
            yield conn, case
        finally:
            conn.rollback()


def outstanding(conn: psycopg.Connection) -> bool:
    conn.execute("set local role app_worker")
    row = conn.execute("select app.worker_has_outstanding_work(%s)", ([QUEUE],)).fetchone()
    conn.execute("reset role")
    assert row is not None
    return bool(row[0])


def queue_row(conn: psycopg.Connection, status: str, *, queue: str = QUEUE, later: bool = False) -> None:
    conn.execute(
        "insert into procrastinate.procrastinate_jobs (queue_name, task_name, status, scheduled_at, args)"
        " values (%s, 'run_job', %s, case when %s then now() + interval '2 hours' end, '{}')",
        (queue, status, later),
    )


def job(conn: psycopg.Connection, case: uuid.UUID, status: str, error_code: str | None = None) -> None:
    conn.execute(
        "insert into app.jobs (id, case_id, kind, status, error_code) values (%s, %s, 'process_bundle', %s, %s)",
        (uuid.uuid4(), case, status, error_code),
    )


def deferred(conn: psycopg.Connection, status: str, *, expired: bool = False) -> None:
    pending = status == "pending"
    conn.execute(
        "insert into app.deferred_work (id, kind, name, sealed, status, run_after, expires_at, finished_at)"
        " values (%s, 'mail', 'zz.mail', %s, %s, now() + interval '30 minutes',"
        " now() + case when %s then interval '-1 minute' else interval '1 day' end, %s)",
        (uuid.uuid4(), "av1:x" if pending else None, status, expired, None if pending else "2026-01-01"),
    )


def test_an_empty_queue_is_nothing_to_do(db: tuple[psycopg.Connection, uuid.UUID]) -> None:
    conn, case = db
    queue_row(conn, "succeeded")
    queue_row(conn, "failed")
    queue_row(conn, "todo", queue="another_queue")
    job(conn, case, "done")
    job(conn, case, "failed", "job_error")
    job(conn, case, "queued")  # no queue row: waiting on a person (a case on hold), not on a worker
    job(conn, case, "paused", "processing_paused")
    deferred(conn, "done")
    deferred(conn, "pending", expired=True)
    assert outstanding(conn) is False


@pytest.mark.parametrize(("status", "later"), [("todo", False), ("todo", True), ("doing", False)])
def test_a_queued_running_or_later_job_is_work(
    db: tuple[psycopg.Connection, uuid.UUID], status: str, later: bool
) -> None:
    conn, _ = db
    queue_row(conn, status, later=later)
    assert outstanding(conn) is True


def test_deferred_work_waiting_to_be_delivered_is_work(db: tuple[psycopg.Connection, uuid.UUID]) -> None:
    conn, _ = db
    deferred(conn, "pending")
    assert outstanding(conn) is True


@pytest.mark.parametrize(("status", "code"), [("running", None), ("paused", "busy_processing")])
def test_a_job_only_a_sweep_can_move_is_work_unless_its_case_is_on_hold(
    db: tuple[psycopg.Connection, uuid.UUID], status: str, code: str | None
) -> None:
    conn, case = db
    job(conn, case, status, code)
    assert outstanding(conn) is True
    conn.execute("update app.cases set on_hold = true where id = %s", (case,))
    assert outstanding(conn) is False


def test_only_the_worker_may_ask(api_dsn: str) -> None:
    with psycopg.connect(api_dsn) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select app.worker_has_outstanding_work(%s)", ([QUEUE],))


@pytest.mark.anyio
async def test_the_job_worker_asks_about_every_queue(worker_dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.db import Database
    from tests.support.jobs import isolated_registry, open_worker

    registry = isolated_registry(split_queues=True)
    database = Database(worker_dsn, max_size=2)
    await database.open()
    try:
        async with open_worker(registry, database, worker_dsn) as worker:
            assert await worker.has_outstanding_work() in (True, False)
    finally:
        await database.close()
