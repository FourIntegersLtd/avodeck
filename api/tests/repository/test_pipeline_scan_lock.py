"""U-069: a short letter is scanned on the quick queue, under its own lock, so it does not wait while the records
are read; scanning it does not start a second read of records that are already waiting their turn."""

from __future__ import annotations

from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features import pipeline
from tests.repository.test_pipeline_support import Harness, empty_answer, harness, text_pdf
from tests.support.ai import ScriptedBedrock
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.jobs import isolated_registry
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> AsyncIterator[Harness]:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        bedrock=ScriptedBedrock([empty_answer("x")]),
    ) as running:
        yield running


async def test_the_scan_takes_its_own_lock_on_the_quick_queue(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert)
    registry = isolated_registry()
    pipeline.register(registry)

    async with api_db.request(scope_for(expert)) as conn:
        job = await registry.enqueue(conn, case, "scan_document")

    row = admin.execute(
        "select lock from procrastinate.procrastinate_jobs where args ->> 'job_id' = %s", (str(job),)
    ).fetchone()
    assert row == (f"case:{case}:scan",)
    assert registry.kinds["scan_document"].interactive


async def test_scanning_the_letter_does_not_queue_a_second_read_of_waiting_records(h: Harness) -> None:
    await h.upload(text_pdf([["Synthetic page"]]))
    await h.drain()
    # The records are waiting to be read again: one read is already queued for them.
    h.admin.execute(
        "update app.document_scans set split_at = null where document_id in"
        " (select d.id from app.documents d join app.cases c using (bundle_id) where c.id = %s)",
        (h.case_id,),
    )
    queued = await h.enqueue("process_bundle")
    scan = await h.enqueue("scan_document")  # the quick queue's priority: it runs before the queued read

    finished = await h.drain()

    assert finished[queued] == finished[scan] == "done"
    reads = h.admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'process_bundle'", (h.case_id,)
    ).fetchone()
    assert reads == (2,), "the first read, and the one that was already waiting"
