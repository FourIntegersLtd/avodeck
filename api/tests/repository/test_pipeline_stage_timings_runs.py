"""Slice A: `stage_timings` keeps one row for every run of a stage, with its real pages and model usage, and none
for a case that is gone."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.features.pipeline import service, stage_timings
from tests.repository.test_pipeline_batches_job import (
    ON,
    PAGES,
    children_of,
    opened,
    process,
    recordings,  # noqa: F401
    storage,  # noqa: F401
)
from tests.repository.test_pipeline_fanout_support import world as run_world
from tests.repository.test_pipeline_focus_scores_table import world
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
ROWS = "select stage, outcome from app.stage_timings where job_id = %s order by started_at"


def timing(case: uuid.UUID, job: uuid.UUID) -> stage_timings.Timing:
    now = datetime.now(UTC)
    return stage_timings.Timing(case, job, "ocr", 1, 1, 1, None, 0, 0, 0, "ok", now, now)


async def test_a_failed_stage_is_recorded_as_failed(
    admin: psycopg.Connection, api_db: Database, worker_dsn: str, auth_env: dict[str, str], seed: Seed, storage: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError

    async with run_world(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, seed=seed, storage=storage
    ) as w:
        monkeypatch.setattr(service, "_read_words", broken)
        with pytest.raises(RuntimeError):
            await service.run_step(w.ctx, w.services, "ocr")
        assert admin.execute(ROWS, (w.ctx.job_id,)).fetchall() == [("ocr", "failed")]


async def test_a_paused_stage_keeps_its_row_when_the_job_resumes(
    admin: psycopg.Connection, api_db: Database, worker_dsn: str, auth_env: dict[str, str], seed: Seed, storage: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    async def paused(*args: Any, **kwargs: Any) -> None:
        raise ProcessingPaused("service_busy")

    async with run_world(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, seed=seed, storage=storage
    ) as w:
        await service.run_step(w.ctx, w.services, "split")
        with monkeypatch.context() as patch:
            patch.setattr(service, "_read_words", paused)
            with pytest.raises(ProcessingPaused):
                await service.run_step(w.ctx, w.services, "ocr")
        await service.run_step(w.ctx, w.services, "ocr")  # a resume after a pause has the same attempt
        got = admin.execute(ROWS, (w.ctx.job_id,)).fetchall()
    assert got == [("split", "ok"), ("ocr", "paused"), ("ocr", "ok")]


async def test_rows_carry_the_pages_embedded_and_the_usage_of_every_model_stage(
    recordings: Any,  # noqa: F811
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: Any,  # noqa: F811
) -> None:
    async with opened(
        ON, recordings, admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, seed=seed, storage=storage
    ) as h:
        await process(h)
        embedded = admin.execute(
            "select sum(pages)::int from app.stage_timings where job_id = any(%s) and stage = 'embed'",
            (children_of(h),),
        ).fetchone()
        assert embedded == (PAGES,)
        recorded = admin.execute(
            "select count(*)::int, coalesce(sum(input_tokens), 0)::int from app.ai_calls"
            " where case_id = %s and task_id = 'T-07c'",
            (h.case_id,),
        ).fetchone()
        timed = admin.execute(
            "select sum(model_calls)::int, sum(input_tokens)::int from app.stage_timings"
            " where case_id = %s and stage = 'missing'",
            (h.case_id,),
        ).fetchone()
        assert recorded is not None and recorded[0] > 0
        assert timed == recorded


def job_ctx(worker: Database, case: uuid.UUID) -> JobContext:
    return JobContext(worker, uuid.uuid4(), case, "process_bundle", 1)


def count(admin: psycopg.Connection, case: uuid.UUID) -> int:
    row = admin.execute("select count(*) from app.stage_timings where case_id = %s", (case,)).fetchone()
    assert row is not None
    return int(row[0])


def ready_to_purge(admin: psycopg.Connection, seed: Seed) -> uuid.UUID:
    case = world(admin, seed)["case"]
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, case))
    return case


def purge(worker_dsn: str, case: uuid.UUID) -> None:
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        conn.execute("select app.purge_case(%s)", (case,))


async def test_nothing_is_written_for_a_purged_case(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    case = ready_to_purge(admin, seed)
    database = Database(worker_dsn)
    await database.open()
    try:
        await stage_timings.write(job_ctx(database, case), timing(case, uuid.uuid4()))
        assert count(admin, case) == 1
        purge(worker_dsn, case)
        await stage_timings.write(job_ctx(database, case), timing(case, uuid.uuid4()))
        assert count(admin, case) == 0
    finally:
        await database.close()


async def test_a_purge_during_a_write_leaves_no_row(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    case = ready_to_purge(admin, seed)
    with psycopg.connect(worker_dsn) as writer:
        writer.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        now = datetime.now(UTC)
        writer.execute(
            stage_timings.INSERT,
            (case, uuid.uuid4(), "ocr", 1, 1, 1, None, 0, 0, 0, "ok", now, now, case),
        )  # written, not yet committed, so the purge cannot see it
        purging = asyncio.create_task(asyncio.to_thread(purge, worker_dsn, case))
        await asyncio.sleep(0.5)
        writer.commit()
        await purging
    assert count(admin, case) == 0
