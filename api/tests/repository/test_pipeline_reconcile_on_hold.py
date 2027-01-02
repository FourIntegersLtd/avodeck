"""Slice A: a case on hold is reconciled all the same (ninth review 3.3 and 4.3), or the pages its expert had read
before the upgrade would stay shut until the hold ends. It is a job of its own, `reconcile_review`, which only
reconciles. Proved with jobs run by the worker to their end. Made-up pages."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import psycopg
import pytest
from psycopg import sql

from app.core import jobs
from app.core.contracts.reading import PageReads
from app.features.pipeline import page_versions, repo, service
from tests.repository.test_pipeline_review_ledger import h, read, storage, sweep, trusted  # noqa: F401 - fixtures
from tests.repository.test_pipeline_support import Harness
from tests.support.db import scope_for
from tests.support.jobs import open_worker
from tests.support.review_rows import add_read

pytestmark = pytest.mark.anyio

# What a reconciliation may write. `jobs` is the queue's own record of the job.
MAY_WRITE = {
    "page_source_versions",
    "page_text_versions",
    "page_review_obligations",
    "page_review_obligation_transfers",
    "page_review_dispositions",
    "case_review_ledgers",
    "jobs",
}


async def before_the_upgrade(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """A case processed before the review tables were filled: each page has its backfilled picture version and no
    text version, the ledger row of migration 0182, and the expert's reads naming no picture."""

    async def not_yet(ctx: jobs.JobContext) -> None: ...

    async def no_version(*args: Any, **kwargs: Any) -> None: ...

    with monkeypatch.context() as m:
        m.setattr(service, "_reconcile", not_yet)
        for write in ("new_source_version", "new_text_version"):
            m.setattr(page_versions, write, no_version)
        await read(h)
    for table in ("page_source_versions", "page_text_versions"):
        made = h.admin.execute(f"select 1 from app.{table} where case_id = %s", (h.case_id,))  # noqa: S608
        assert made.fetchone() is None
    h.admin.execute("delete from app.case_review_ledgers where case_id = %s", (h.case_id,))
    for page in h.pages():
        h.admin.execute(
            "insert into app.page_source_versions (case_id, page_id, source_event, legacy)"
            " values (%s, %s, 'backfill:zz', true)",
            (h.case_id, page["id"]),
        )
        add_read(h.admin, h.case_id, page["id"], h.expert, None)
    h.admin.execute(
        "insert into app.case_review_ledgers (case_id, pages_total, pages_versioned, pages_reconciled)"
        " values (%s, %s, 0, 0)",
        (h.case_id, len(h.pages())),
    )


def hold(h: Harness) -> None:  # noqa: F811
    h.admin.execute("update app.cases set on_hold = true where id = %s", (h.case_id,))


async def work(h: Harness) -> None:  # noqa: F811
    """Runs the worker until every job of the case has ended or is waiting for the hold."""
    resting = (
        "select count(*) from app.jobs where case_id = %s and status not in ('done', 'failed')"
        " and not (status = 'queued' and error_code is not distinct from 'case_on_hold')"
    )
    async with open_worker(h.registry, h.worker_db, h.worker_dsn) as worker:
        task = asyncio.create_task(worker.run(concurrency=1))
        try:
            async with asyncio.timeout(60):
                while h.admin.execute(resting, (h.case_id,)).fetchone() != (0,):
                    assert not task.done()
                    await asyncio.sleep(0.05)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def open_pages(h: Harness) -> list[bool]:  # noqa: F811
    """Rule 3's answer for each page: would its suggestions be shown to the expert?"""
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return [await PageReads().has_read(conn, h.case_id, n, h.expert) for n in range(1, len(h.pages()) + 1)]


def jobs_of(h: Harness, *kinds: str) -> list[tuple[Any, ...]]:  # noqa: F811
    return h.admin.execute(
        "select kind, status, error_code from app.jobs where case_id = %s and kind = any(%s) order by created_at",
        (h.case_id, list(kinds)),
    ).fetchall()


def snapshot(h: Harness) -> dict[str, set[str]]:  # noqa: F811
    """Every row of every app table, as text."""
    names = h.admin.execute(
        "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace"
        " where n.nspname = 'app' and c.relkind in ('r', 'p') and not c.relispartition"
    ).fetchall()
    return {
        name: {
            r[0]
            for r in h.admin.execute(sql.SQL("select t::text from app.{} t").format(sql.Identifier(name))).fetchall()
        }
        for (name,) in names
    }


async def test_a_held_cases_read_pages_open_again(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    assert await open_pages(h) == [False, False]
    await sweep(h)
    await work(h)
    assert jobs_of(h, "compare_copies", "reconcile_review") == [("reconcile_review", "done", None)]
    assert await open_pages(h) == [True, True]
    assert trusted(h)


async def test_it_writes_only_review_rows_and_calls_nothing(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    before = snapshot(h)
    asked = (len(h.bedrock.requests), None if h.ocr is None else len(h.ocr.sent))
    await work(h)
    after = snapshot(h)
    assert {name for name in after if after[name] != before[name]} <= MAY_WRITE
    assert after["page_text_versions"]
    for name in MAY_WRITE - {"jobs", "case_review_ledgers", "page_source_versions", "page_text_versions"}:
        assert before[name] <= after[name], name
    for name in ("page_source_versions", "page_text_versions", "case_review_ledgers", "jobs"):
        assert len(after[name]) >= len(before[name]), f"{name}: nothing is deleted"
    assert len(after["jobs"]) == len(before["jobs"]), "it starts no other job"
    assert (len(h.bedrock.requests), None if h.ocr is None else len(h.ocr.sent)) == asked


async def test_a_comparison_already_waiting_for_the_hold_does_not_stand_in_its_way(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await before_the_upgrade(h, monkeypatch)
    await sweep(h)  # queued, and then the case is put on hold before the worker gets to it
    hold(h)
    await work(h)
    assert jobs_of(h, "compare_copies") == [("compare_copies", "queued", "case_on_hold")]
    await sweep(h)
    await work(h)
    await sweep(h)  # once is enough
    assert jobs_of(h, "reconcile_review") == [("reconcile_review", "done", None)]
    assert await open_pages(h) == [True, True]


async def test_it_does_not_wait_for_a_run_that_the_hold_has_stopped(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await before_the_upgrade(h, monkeypatch)
    hold(h)

    async def busy(*args: Any) -> bool:
        return True  # a page-batch run parked when the case was put on hold

    monkeypatch.setattr(repo, "case_busy", busy)
    await sweep(h)
    await work(h)
    assert jobs_of(h, "reconcile_review") == [("reconcile_review", "done", None)]


async def test_taken_off_hold_before_it_runs_it_waits_for_a_run_that_is_reading(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    h.admin.execute("update app.cases set on_hold = false where id = %s", (h.case_id,))

    async def busy(*args: Any) -> bool:
        return True

    monkeypatch.setattr(repo, "case_busy", busy)
    await h.drain()
    ((_, status, _code),) = jobs_of(h, "reconcile_review")
    assert status not in ("done", "failed")
    assert not trusted(h)


async def test_one_paused_while_off_hold_does_not_stand_in_when_the_case_is_held_again(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    for status, why in (("running", None), ("paused", "busy_processing")):  # it ran while the case was off hold
        h.admin.execute(
            "update app.jobs set status = %s, error_code = %s where case_id = %s and kind = 'reconcile_review'",
            (status, why, h.case_id),
        )
    await sweep(h)
    await sweep(h)  # one more is queued, and no more than one
    assert [s for _, s, _ in jobs_of(h, "reconcile_review")] == ["paused", "queued"]


async def test_one_an_old_worker_set_aside_for_the_hold_does_not_stand_in(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker from before 0186 does not know the kind runs on a held case, so it leaves the job for the hold."""
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    h.admin.execute(
        "update app.jobs set error_code = 'case_on_hold' where case_id = %s and kind = 'reconcile_review'",
        (h.case_id,),
    )
    await sweep(h)
    await sweep(h)  # one more is queued, and no more than one
    assert [why for _, _, why in jobs_of(h, "reconcile_review")] == ["case_on_hold", None]


@pytest.mark.parametrize(("kind", "ending"), [("process_pages", "failed"), ("score_focus", "done")])
async def test_one_set_aside_for_the_hold_does_not_stand_in_after_a_later_run(
    h: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    ending: str,
) -> None:
    """The same, for a ledger already filled that a later run has left behind (0187's second look at the queue)."""
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    await work(h)
    queued = (
        "insert into app.jobs (case_id, kind, priority, code_version) select case_id, %s, priority, code_version"
        " from app.jobs where case_id = %s and kind = 'reconcile_review' order by created_at limit 1 returning id"
    )
    run = h.admin.execute(queued, (kind, h.case_id)).fetchone()
    assert run is not None
    for status in ("running", ending):
        h.admin.execute("update app.jobs set status = %s where id = %s", (status, run[0]))
    h.admin.execute("update app.jobs set finished_at = now() where id = %s", (run[0],))
    parked = h.admin.execute(queued, ("reconcile_review", h.case_id)).fetchone()
    assert parked is not None
    h.admin.execute("update app.jobs set error_code = 'case_on_hold' where id = %s", (parked[0],))
    await sweep(h)
    await sweep(h)  # one more is queued, and no more than one
    assert [(s, why) for _, s, why in jobs_of(h, "reconcile_review")][1:] == [
        ("queued", "case_on_hold"),
        ("queued", None),
    ]


async def test_reconciling_a_held_case_again_changes_nothing(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await before_the_upgrade(h, monkeypatch)
    hold(h)
    await sweep(h)
    await work(h)
    before = snapshot(h)
    await h.enqueue("reconcile_review")
    await work(h)
    assert {r[1] for r in jobs_of(h, "reconcile_review")} == {"done"}
    after = snapshot(h)
    assert {name for name in after if after[name] != before[name]} == {"jobs"}


async def test_a_case_not_on_hold_is_reconciled_as_before(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await before_the_upgrade(h, monkeypatch)
    await sweep(h)
    await work(h)
    assert jobs_of(h, "compare_copies", "reconcile_review") == [("compare_copies", "done", None)]


def test_only_the_step_that_just_reconciles_runs_on_hold() -> None:
    assert jobs.registry.kinds["reconcile_review"].runs_on_hold
    assert not jobs.registry.kinds["compare_copies"].runs_on_hold


def test_the_database_knows_the_kind(admin: psycopg.Connection) -> None:
    row = admin.execute(
        "select action, interactive from app.job_kind_actions where kind = 'reconcile_review'"
    ).fetchone()
    assert row == ("case.upload", False)
