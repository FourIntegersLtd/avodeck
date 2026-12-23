"""The case leaves `draft` and `processing` however the bundle job ends (state-machines.md, Case; U-003, U-010, U-019).

- `POST /v1/cases/{id}/process` with no records file is refused (422 `invalid`, field `records`), and nothing is queued.
- Otherwise it moves the case `draft` -> `processing`.
- A finished job moves it to `active`, whether it was started by that press or by a file passing its scan.
- A job that failed, or that waits for a person (stopped, cost guard), leaves the case `active` with its retry: the
  housekeeping sweep does it. A pause the worker resumes by itself leaves it in `processing`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_control import PAGES, CancellingBedrock, answer
from tests.repository.test_pipeline_support import Harness, harness, text_pdf
from tests.support.ai import ScriptedBedrock
from tests.support.files import local_storage
from tests.support.jobs import open_worker
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture(params=BOTH, ids=lambda c: c.codes[0])
async def h(
    request: pytest.FixtureRequest,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> AsyncIterator[Harness]:
    combo: Combo = request.param
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        bedrock=ScriptedBedrock([answer(default_library().combine(*combo.codes))]),
    ) as running:
        yield running


def status_of(h: Harness) -> str:
    row = h.admin.execute("select status from app.cases where id = %s", (h.case_id,)).fetchone()
    assert row is not None
    return str(row[0])


async def press(h: Harness) -> uuid.UUID:
    sent = await h.client.post(f"/v1/cases/{h.case_id}/process")
    assert sent.status_code == 202, sent.status_code
    return uuid.UUID(sent.json()["job_id"])


async def sweep(h: Harness) -> None:
    async with open_worker(h.registry, h.worker_db, h.worker_dsn) as worker:
        await worker.run_sweeps()


def end_jobs(h: Harness, status: str, code: str | None = None) -> None:
    """Every bundle job of the case ends this way without running (the queue's own rows are left alone)."""
    h.admin.execute(
        "update app.jobs set status = 'running' where case_id = %s and status = 'queued'", (h.case_id,)
    )
    h.admin.execute(
        "update app.jobs set status = %s, error_code = %s where case_id = %s and status = 'running'",
        (status, code, h.case_id),
    )


async def test_prepare_is_refused_with_no_records(h: Harness) -> None:
    sent = await h.client.post(f"/v1/cases/{h.case_id}/process")
    assert sent.status_code == 422, sent.status_code
    assert sent.json()["error"]["code"] == "invalid"
    assert sent.json()["error"]["fields"] == ["records"]
    assert h.job_ids() == []
    assert status_of(h) == "draft"


async def test_prepare_moves_the_case_to_processing_and_a_finished_job_to_active(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    await press(h)
    assert status_of(h) == "processing"
    assert set((await h.drain()).values()) == {"done"}
    assert status_of(h) == "active"


async def test_records_that_pass_their_scan_make_the_case_active(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    assert set((await h.drain()).values()) == {"done"}
    assert status_of(h) == "active"


async def test_a_failed_job_leaves_the_case_active(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    await press(h)
    end_jobs(h, "failed", "job_error")
    assert status_of(h) == "processing"
    await sweep(h)
    assert status_of(h) == "active"


async def test_stopping_after_pages_were_cut_leaves_the_case_active(h: Harness) -> None:
    bedrock = CancellingBedrock(h.bedrock.script)
    bedrock.client, bedrock.path = h.client, f"/v1/cases/{h.case_id}/process/cancel"
    h.bedrock.__class__, h.bedrock.__dict__ = CancellingBedrock, bedrock.__dict__
    await h.upload(text_pdf(PAGES[:3]))
    await press(h)
    await h.drain()
    assert h.pages()
    await sweep(h)
    assert status_of(h) == "active"


async def test_a_stop_before_any_page_was_cut_stays_in_processing(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    await press(h)
    end_jobs(h, "paused", "cancelled")
    await sweep(h)
    assert status_of(h) == "processing"


async def test_a_pause_that_resumes_by_itself_stays_in_processing(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    await press(h)
    end_jobs(h, "paused", "service_busy")
    await sweep(h)
    assert status_of(h) == "processing"


async def test_a_job_still_waiting_stays_in_processing(h: Harness) -> None:
    await h.upload(text_pdf(PAGES[:1]))
    await press(h)
    await sweep(h)
    assert status_of(h) == "processing"


async def summary_of(h: Harness) -> dict[str, object]:
    got = await h.client.get(f"/v1/cases/{h.case_id}/bundle/summary")
    assert got.status_code == 200, got.status_code
    return dict(got.json())


async def test_the_bundle_summary_names_the_pages_not_yet_read(h: Harness) -> None:
    """U-015: a job that stopped part way leaves pages the screen can name and offer to read."""
    await h.upload(text_pdf(PAGES[:3]))
    assert set((await h.drain()).values()) == {"done"}
    done = await summary_of(h)
    assert (done["unread_pages"], done["processing"]) == ([], False)
    h.admin.execute(
        "update app.page_analysis set extracted_at = null where page_id in"
        " (select id from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = 2)",
        (h.case_id,),
    )
    stopped = await summary_of(h)
    assert (stopped["unread_pages"], stopped["processing"]) == ([2], False)
    await press(h)
    reading = await summary_of(h)
    assert reading["processing"] is True
