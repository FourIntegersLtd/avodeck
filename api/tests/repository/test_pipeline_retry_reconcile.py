"""Slice A: "Try again" puts back a failed `compare_copies` or `reconcile_review`, which housekeeping will not queue a
second time, and screen 07 is told of it. Jobs are run by the worker to their end. Made-up pages."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.http.test_pipeline_retry_routes import failed_job, row
from tests.repository.test_pipeline_focus_job import choose, focus_on  # noqa: F401 - a fixture
from tests.repository.test_pipeline_reconcile_core_basis import PERIOD, entry_in_the_period, queued, state
from tests.repository.test_pipeline_review_ledger import h, read, storage, sweep  # noqa: F401 - fixtures
from tests.repository.test_pipeline_support import Harness
from tests.support.focus import add_focus_version

pytestmark = pytest.mark.anyio

KINDS = ["compare_copies", "reconcile_review"]


async def stale_basis(h: Harness) -> None:  # noqa: F811
    """Read with focused review off, then switched on with a period: the ledger no longer holds."""
    choose(h.admin, h.case_id, False)
    await read(h)
    entry_in_the_period(h)
    add_focus_version(h.admin, h.case_id, 1, h.expert, PERIOD)
    choose(h.admin, h.case_id, True)
    assert (await state(h))[0] is False


def fail(h: Harness, job: uuid.UUID) -> None:  # noqa: F811
    h.admin.execute("set search_path = procrastinate, public")
    h.admin.execute(
        "update procrastinate.procrastinate_jobs set status = 'succeeded' where args->>'job_id' = %s", (str(job),)
    )
    h.admin.execute("reset search_path")
    h.admin.execute("update app.jobs set status = 'running', attempts = 3 where id = %s", (job,))
    h.admin.execute("update app.jobs set status = 'failed', error_code = 'job_error' where id = %s", (job,))


async def followed(h: Harness) -> Any:  # noqa: F811
    got = await h.client.get(f"/v1/cases/{h.case_id}/process")
    assert got.status_code == 200, got.text
    return got.json()["job"]


async def retry(h: Harness) -> Any:  # noqa: F811
    got = await h.client.post(f"/v1/cases/{h.case_id}/process/retry")
    assert got.status_code == 200, got.text
    return got.json()


async def test_a_failed_compare_the_sweep_gave_up_on_is_put_back_and_the_case_is_reconciled(
    h: Harness,  # noqa: F811
    focus_on: None,  # noqa: F811
) -> None:
    await stale_basis(h)
    await sweep(h)
    (job,) = h.admin.execute(
        "select id from app.jobs where case_id = %s and kind = 'compare_copies' and status = 'queued'", (h.case_id,)
    ).fetchone()  # type: ignore[misc]
    fail(h, job)
    made = queued(h)
    await sweep(h)
    assert queued(h) == made, "the sweep does not queue it again"
    told = await followed(h)
    assert (told["id"], told["kind"], told["status"]) == (str(job), "compare_copies", "failed")
    assert await retry(h) == {"requeued": 1}
    assert row(h, job)[0] == "queued"
    await h.drain()
    assert await state(h) == (True, [1])


@pytest.mark.parametrize("kind", KINDS)
async def test_a_failed_job_of_each_kind_is_put_back_and_the_case_is_reconciled(
    h: Harness,  # noqa: F811
    focus_on: None,  # noqa: F811
    kind: str,
) -> None:
    await stale_basis(h)
    job = await failed_job(h, kind, "job_error")
    assert (await followed(h))["kind"] == kind
    assert await retry(h) == {"requeued": 1}
    await h.drain()
    assert row(h, job)[0] == "done"
    assert await state(h) == (True, [1])


@pytest.mark.parametrize("kind", KINDS)
async def test_it_is_put_back_at_most_five_times(h: Harness, focus_on: None, kind: str) -> None:  # noqa: F811
    await stale_basis(h)
    job = await failed_job(h, kind, "job_error")
    for _ in range(5):
        assert await retry(h) == {"requeued": 1}
        fail(h, job)
    got = await h.client.post(f"/v1/cases/{h.case_id}/process/retry")
    assert (got.status_code, got.json()["error"]["code"]) == (409, "retry_limit")


@pytest.mark.parametrize("older", ["process_bundle", "process_pages", "reprocess_case", "scan_document"])
@pytest.mark.parametrize("kind", KINDS)
async def test_try_again_on_a_stopped_reconcile_puts_back_that_job_alone(
    h: Harness,  # noqa: F811
    focus_on: None,  # noqa: F811
    kind: str,
    older: str,
) -> None:
    """An older failed job that reads pages can lead to paid model calls: the screen never showed it."""
    await stale_basis(h)
    old = await failed_job(h, older, "job_error")
    h.admin.execute("update app.jobs set created_at = created_at - interval '1 day' where id = %s", (old,))
    job = await failed_job(h, kind, "job_error")
    assert (await followed(h))["id"] == str(job)
    assert await retry(h) == {"requeued": 1}
    assert (row(h, job)[0], row(h, old)[0]) == ("queued", "failed")


async def test_try_again_pressed_twice_never_puts_back_an_older_job_that_reads_pages(
    h: Harness,  # noqa: F811
    focus_on: None,  # noqa: F811
) -> None:
    """A second press, or a second tab: the compare is queued by then, and the bundle job shown is done."""
    await stale_basis(h)
    old = await failed_job(h, "process_bundle", "job_error")
    h.admin.execute("update app.jobs set created_at = created_at - interval '1 day' where id = %s", (old,))
    job = await failed_job(h, "compare_copies", "job_error")
    assert await retry(h) == {"requeued": 1}
    assert await retry(h) == {"requeued": 0}
    assert (row(h, job)[0], row(h, old)[0]) == ("queued", "failed")


async def test_try_again_on_a_failed_bundle_job_still_puts_back_every_failed_job(
    h: Harness,  # noqa: F811
    focus_on: None,  # noqa: F811
) -> None:
    await stale_basis(h)
    compare = await failed_job(h, "compare_copies", "job_error")
    bundle = await failed_job(h, "process_bundle", "job_error")
    assert (await followed(h))["id"] == str(bundle)
    assert await retry(h) == {"requeued": 2}
    assert (row(h, compare)[0], row(h, bundle)[0]) == ("queued", "queued")


async def test_an_old_failure_is_not_shown_once_the_case_is_reconciled(h: Harness) -> None:  # noqa: F811
    await read(h)
    await failed_job(h, "compare_copies", "job_error")
    assert (await followed(h))["kind"] == "process_bundle"
