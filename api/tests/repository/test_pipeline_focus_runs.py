"""Slice A, P2b: runs and their events in the database. Made-up words; no model is called."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from typing import Any

import psycopg
import pytest

from app.features.pipeline import focus_runs
from app.features.pipeline.focus_runs import RunConfig
from tests.repository.test_pipeline_page_versions_support import World, make_world
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def w(admin: psycopg.Connection, seed: Seed, worker_dsn: str) -> World:
    return make_world(admin, seed, worker_dsn)


def config(focus: uuid.UUID, **changed: Any) -> RunConfig:
    base = RunConfig(
        focus_version_id=focus,
        model_id="zz-model",
        prompt_version="zz.1",
        prompt_hash="zz-hash",
        pack_versions={"jurisdiction": "zz@1"},
        max_output_tokens=8192,
        batch_settings={"entries_per_call": 30},
        code_version=None,
    )
    return replace(base, **changed)


def focus_of(w: World, number: int = 1) -> uuid.UUID:
    return add_focus_version(w.admin, w.case_id, number, w.expert)


def running_job(w: World) -> uuid.UUID:
    job = w.seed.job(w.case_id, kind="read_focus_entries")
    w.admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    return job


def stop(w: World, job: uuid.UUID) -> None:
    w.admin.execute("update app.jobs set status = 'done' where id = %s", (job,))


async def opened(w: World, cfg: RunConfig, job: uuid.UUID, *waiting: uuid.UUID) -> uuid.UUID:
    async with w.job() as conn:
        return await focus_runs.open_run(conn, w.case_id, cfg, job_id=job, waiting=waiting)


async def ended(w: World, job: uuid.UUID) -> None:
    async with w.job() as conn:
        await focus_runs.end(conn, w.case_id, job)


async def status(w: World, run: uuid.UUID) -> str:
    async with w.job() as conn:
        return await focus_runs.status(conn, w.case_id, run)


async def test_two_workers_on_one_case_open_one_run(w: World) -> None:
    focus = focus_of(w)
    first, second = running_job(w), running_job(w)
    entry = uuid.uuid4()
    a, b = await asyncio.gather(opened(w, config(focus), first, entry), opened(w, config(focus), second, entry))
    assert a == b
    assert w.rows("select count(*) from app.focus_runs where case_id = %s") == [(1,)]
    await ended(w, first)
    stop(w, first)
    assert await status(w, a) == "running", "the other job is still at it"
    await ended(w, second)
    assert await status(w, a) == "finished_with_unread"


@pytest.mark.parametrize(
    "changed",
    [{"model_id": "zz-other"}, {"prompt_version": "zz.2"}, {"pack_versions": {"jurisdiction": "zz@2"}}],
)
async def test_a_changed_configuration_starts_a_new_run_and_an_unchanged_one_does_not(
    w: World, changed: dict[str, Any]
) -> None:
    focus = focus_of(w)
    job = running_job(w)
    first = await opened(w, config(focus), job)
    assert await opened(w, config(focus), job) == first
    assert await opened(w, config(focus), running_job(w)) == first
    assert await opened(w, config(focus, **changed), job) != first


async def test_a_run_with_no_job_left_to_finish_it_is_abandoned(w: World) -> None:
    job = running_job(w)
    run = await opened(w, config(focus_of(w)), job, uuid.uuid4())
    assert await status(w, run) == "running"
    stop(w, job)
    assert await status(w, run) == "abandoned"


async def test_a_finished_run_is_not_continued(w: World) -> None:
    focus = focus_of(w)
    job = running_job(w)
    first = await opened(w, config(focus), job)
    await ended(w, job)
    assert await status(w, first) == "finished"
    assert await opened(w, config(focus), running_job(w)) != first


@pytest.mark.parametrize("table", ["focus_runs", "focus_run_events", "focus_run_results"])
async def test_update_and_delete_raise(w: World, table: str) -> None:
    job = running_job(w)
    run = await opened(w, config(focus_of(w)), job, uuid.uuid4())
    if table == "focus_run_results":
        page = w.pages[0]
        w.admin.execute(
            "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, batch_id, status)"
            " values (%s, %s, %s, %s, %s, 'not_read')",
            (w.case_id, run, uuid.uuid4(), page, uuid.uuid4()),
        )
    key = "id" if table == "focus_runs" else "run_id"
    for query in (f"update app.{table} set case_id = case_id", f"delete from app.{table}"):  # noqa: S608
        with pytest.raises(psycopg.Error, match="append-only"), w.admin.transaction():
            w.admin.execute(f"{query} where {key} = %s", (run,))
    for role in ("app_api", "app_worker"):
        for right in ("update", "delete"):
            found = w.admin.execute("select has_table_privilege(%s, %s, %s)", (role, f"app.{table}", right))
            assert found.fetchone() == (False,), f"{role} {right} {table}"


async def test_a_row_of_another_case_is_refused_by_the_key(
    w: World, admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    other = make_world(admin, seed, worker_dsn)
    run = await opened(w, config(focus_of(w)), running_job(w))
    with pytest.raises(psycopg.errors.ForeignKeyViolation), admin.transaction():
        admin.execute(
            "insert into app.focus_run_events (case_id, run_id, kind, job_id) values (%s, %s, 'job_joined', %s)",
            (other.case_id, run, uuid.uuid4()),
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation), admin.transaction():
        await opened(other, config(focus_of(w, 2)), running_job(other))


async def test_an_obligation_names_a_run_of_its_own_case_or_none(
    w: World, admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    other = make_world(admin, seed, worker_dsn)
    theirs = await opened(other, config(focus_of(other)), running_job(other))
    mine = await opened(w, config(focus_of(w)), running_job(w))
    source = await w.version(w.pages[0])
    query = (
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key, issue_id,"
        " run_id) values (%s, %s, %s, 'ai_positive', 'zz', %s, %s)"
    )
    for wrong in (uuid.uuid4(), theirs):
        with pytest.raises(psycopg.errors.ForeignKeyViolation), admin.transaction():
            admin.execute(query, (w.case_id, w.pages[0], source, uuid.uuid4(), wrong))
    admin.execute(query, (w.case_id, w.pages[0], source, uuid.uuid4(), mine))
