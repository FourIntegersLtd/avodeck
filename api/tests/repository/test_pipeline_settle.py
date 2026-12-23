"""The sweep over cases left in `draft` or `processing` (state-machines.md, Case; F144): a case whose bundle job
finished with no numbered pages is opened so nothing is stuck, and only once "Prepare" was pressed."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.seed import Seed


def refused_only(seed: Seed, admin: psycopg.Connection, *, status: str, job_status: str) -> uuid.UUID:
    """A case whose only records file the scan refused, with its bundle job ended as `job_status`."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status=status)
    document = seed.document(case_id)
    admin.execute(
        "insert into app.document_scans (document_id, bundle_id, clean, signature)"
        " values (%s, (select bundle_id from app.cases where id = %s), false, 'synthetic')",
        (document, case_id),
    )
    job = seed.job(case_id)
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    admin.execute("update app.jobs set status = %s where id = %s", (job_status, job))
    return case_id


def settled_status(admin: psycopg.Connection, worker_dsn: str, case_id: uuid.UUID) -> str:
    with psycopg.connect(worker_dsn, autocommit=True) as worker:
        worker.execute("select app.pipeline_settle_cases(%s)", ([],))
    row = admin.execute("select status from app.cases where id = %s", (case_id,)).fetchone()
    assert row is not None
    return str(row[0])


@pytest.mark.parametrize("job_status", ["done", "failed"])
def test_a_finished_job_with_no_pages_leaves_processing(
    seed: Seed, admin: psycopg.Connection, worker_dsn: str, job_status: str
) -> None:
    case_id = refused_only(seed, admin, status="processing", job_status=job_status)
    assert settled_status(admin, worker_dsn, case_id) == "active"
    assert admin.execute("select count(*) from app.notifications where case_id = %s", (case_id,)).fetchone() == (0,)


def test_a_draft_with_no_pages_is_left_alone(seed: Seed, admin: psycopg.Connection, worker_dsn: str) -> None:
    case_id = refused_only(seed, admin, status="draft", job_status="done")
    assert settled_status(admin, worker_dsn, case_id) == "draft"
