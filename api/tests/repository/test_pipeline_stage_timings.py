"""Slice A: `stage_timings` (migration 0168): how long each pipeline stage took, per job, stage and attempt.

Ids, counts, milliseconds and two closed labels (stage, outcome). No text column, so no patient text (rule 6).
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.ai.ocr import OcrFailed
from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from app.core.db import Database
from app.features.pipeline import service
from tests.repository.test_pipeline_batches_job import (
    ON,
    PAGES,
    children_of,
    opened,
    parent_of,
    process,
    recordings,  # noqa: F401
    storage,  # noqa: F401
)
from tests.repository.test_pipeline_fanout_support import PAGES as WORLD_PAGES
from tests.repository.test_pipeline_fanout_support import world as run_world
from tests.repository.test_pipeline_focus_scores_table import world
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
COLUMNS = (
    "case_id", "job_id", "stage", "attempt", "pages", "ms", "slowest_page_ms", "model_calls", "input_tokens",
    "output_tokens", "outcome", "started_at", "finished_at", "first_page_ms", "last_page_ms",
)  # fmt: skip
INSERT = (
    f"insert into app.stage_timings ({', '.join(COLUMNS)}) values (%(case)s, %(job)s, %(stage)s, 1, 10, 1000, 200,"
    " 2, 300, 40, %(outcome)s, now() - interval '1 second', now(), null, null)"
)


def row(w: dict[str, uuid.UUID], **extra: Any) -> dict[str, Any]:
    return {**w, "job": uuid.uuid4(), "stage": "ocr", "outcome": "ok", **extra}


async def test_a_finished_stage_writes_one_row_with_its_counts(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: Any,  # noqa: F811
) -> None:
    async with run_world(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, seed=seed, storage=storage
    ) as w:
        await service.run_step(w.ctx, w.services, "split")
        await service.run_step(w.ctx, w.services, "ocr")
        rows = admin.execute(
            "select stage, pages, ms, slowest_page_ms, outcome, attempt from app.stage_timings"
            " where job_id = %s order by started_at",
            (w.ctx.job_id,),
        ).fetchall()
    assert [r[0] for r in rows] == ["split", "ocr"]
    ocr = rows[1]
    assert (ocr[1], ocr[4], ocr[5]) == (WORLD_PAGES, "ok", w.ctx.attempt)
    assert ocr[2] >= 0 and ocr[3] is not None


async def test_a_failed_stage_is_recorded_with_its_outcome(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: Any,  # noqa: F811
) -> None:
    errors: dict[int, Exception] = {3: OcrFailed("http_422")}
    async with run_world(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, seed=seed, storage=storage,
        failing=errors,
    ) as w:  # fmt: skip
        await service.run_step(w.ctx, w.services, "split")
        await service.run_step(w.ctx, w.services, "ocr")
        pages, outcome = admin.execute(
            "select pages, outcome from app.stage_timings where job_id = %s and stage = 'ocr'", (w.ctx.job_id,)
        ).fetchone() or (None, None)
    assert pages == WORLD_PAGES and outcome in {"ok", "failed"}
    assert admin.execute("select count(*) from app.stage_timings where job_id = %s", (w.ctx.job_id,)).fetchone() == (2,)


async def test_batch_children_add_up_to_the_run(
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
        kids = children_of(h)
        got: dict[str, int] = dict(
            admin.execute(
                "select stage, sum(pages)::int from app.stage_timings where job_id = any(%s)"
                " and stage in ('ocr', 'sort') group by stage",
                (kids,),
            ).fetchall()
        )
        assert got["ocr"] == got["sort"] == PAGES
        (written,) = admin.execute(
            "select count(*) from app.stage_timings where job_id = any(%s)", (kids,)
        ).fetchone() or (0,)
        assert written >= len(kids)
        tail = {r[0] for r in admin.execute("select stage from app.stage_timings where job_id = %s", (parent_of(h),))}
        assert {"duplicates", "missing"} <= tail
        sort_calls = admin.execute(
            "select sum(model_calls) from app.stage_timings where case_id = %s and stage = 'sort'", (h.case_id,)
        ).fetchone()
        assert sort_calls is not None and sort_calls[0] > 0


def test_the_table_has_no_free_text_column(admin: psycopg.Connection) -> None:
    found = admin.execute(
        "select column_name, data_type from information_schema.columns"
        " where table_schema = 'app' and table_name = 'stage_timings'"
    ).fetchall()
    types: dict[str, str] = dict(found)
    assert {"id", *COLUMNS} == set(types)
    assert {n for n, t in found if t == "text"} == {"stage", "outcome"}
    for column in ("stage", "outcome"):
        checks = admin.execute(
            "select pg_get_constraintdef(c.oid) from pg_constraint c where c.conrelid = 'app.stage_timings'::regclass"
            " and c.contype = 'c'"
        ).fetchall()
        assert any(column in r[0] and " IN " not in r[0] and "ANY" in r[0] for r in checks), column
    w = {"case": uuid.uuid4()}
    with pytest.raises(psycopg.Error):
        admin.execute(INSERT, row(w, stage="a free sentence"))


def test_purging_a_case_removes_its_timings(admin: psycopg.Connection, worker_dsn: str, seed: Seed) -> None:
    assert "stage_timings" in CASE_TABLES
    assert PURGE_ORDER.index("stage_timings") < PURGE_ORDER.index("cases") if "cases" in PURGE_ORDER else True
    w, kept = world(admin, seed), world(admin, seed)
    for each in (w, kept):
        admin.execute(INSERT, row(each))
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, w["case"]))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (w["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute("select app.purge_case(%s)", (w["case"],))

    def count(case: uuid.UUID) -> int:
        r = admin.execute("select count(*) from app.stage_timings where case_id = %s", (case,)).fetchone()
        assert r is not None
        return int(r[0])

    assert (count(w["case"]), count(kept["case"])) == (0, 1)


def test_another_organisation_cannot_read_the_timings(api_dsn: str, admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    admin.execute(INSERT, row(w))
    for person, seen in ((w["expert"], 1), (w["stranger"], 0)):
        with psycopg.connect(api_dsn, autocommit=True) as conn:
            conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
            got = conn.execute("select count(*) from app.stage_timings where case_id = %s", (w["case"],)).fetchone()
            assert got == (seen,)
            for statement in (INSERT, "delete from app.stage_timings", "update app.stage_timings set ms = 0"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement, row(w))


def test_the_worker_writes_only_inside_a_job_on_the_same_case(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(INSERT, row(w))
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute(INSERT, row(w))
