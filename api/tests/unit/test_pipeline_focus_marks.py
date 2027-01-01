"""Slice A, P2a: the marks of a screening job and the pure figures made from its batch rows. Numbers only.

The marks are written by SQL, so the tests of them use the local database. Words are made up; no model is called."""

# ruff: noqa: F811  (the fixtures are imported from the read job's tests and named again as arguments)
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelUnavailable
from app.features.pipeline import focus_measure, focus_read_repo
from tests.repository.test_pipeline_focus_job import focus_on, run  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    freeze,
    h,
    reader,
    storage,
)
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]

MARKS = "sorted_at, first_ai_answer_at, screened_at, core_graded_at"


def marks(admin: psycopg.Connection, h: Any) -> list[tuple[Any, ...]]:
    return admin.execute(
        f"select m.job_id, {MARKS} from app.focus_job_marks m join app.jobs j on j.id = m.job_id"
        " where j.case_id = %s order by j.created_at",
        (h.case_id,),
    ).fetchall()


async def seeded(admin: psycopg.Connection, seed: Seed, h: Any, *texts: str) -> None:
    rows = Dated(admin, seed, h)
    for text in texts:
        await rows.entry(text)
    freeze(admin, h)


async def test_each_mark_is_recorded_once_and_not_moved_by_a_second_write(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    await seeded(admin, seed, h, "zz zzclear", "zz zz")
    await run(h)
    [(job_id, sorted_at, first_at, screened_at, _)] = marks(admin, h)
    assert sorted_at <= first_at <= screened_at
    later = datetime.now(UTC) + timedelta(days=1)
    async with h.worker_db.job(h.case_id) as conn:
        for name in ("sorted_at", "first_ai_answer_at", "screened_at"):
            await focus_read_repo.mark(conn, job_id, name, later)
    assert marks(admin, h) == [(job_id, sorted_at, first_at, screened_at, None)]


async def test_a_search_the_model_never_answered_is_not_screened(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await seeded(admin, seed, h, "zz zz")
    reader.script = [ModelUnavailable("zz")] * 10
    await run(h)
    [(_, sorted_at, first_at, screened_at, _)] = marks(admin, h)
    assert sorted_at is not None
    assert (first_at, screened_at) == (None, None)


async def test_core_graded_at_stays_null_when_core_grading_does_not_run(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    await seeded(admin, seed, h, "zz zz")
    await run(h)
    [row] = marks(admin, h)
    assert row[3] is not None and row[4] is None


async def test_a_failed_measurement_write_never_fails_the_job(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(conn: Any, *args: Any, **kwargs: Any) -> None:
        await conn.execute("select 1 / 0")

    monkeypatch.setattr(focus_read_repo, "mark", broken)
    monkeypatch.setattr(focus_read_repo, "store_usage", broken)
    await seeded(admin, seed, h, "zz zzclear")
    await run(h)  # asserts both jobs are done
    found = admin.execute("select status from app.focus_ai_reads where case_id = %s", (h.case_id,)).fetchall()
    assert found == [("read",)]


def test_output_tokens_per_entry_and_per_issue_add_up_to_the_batch_total() -> None:
    for total, parts in ((100, 3), (5, 10), (0, 4), (17, 1)):
        shares = focus_measure.shares(total, parts)
        assert shares is not None
        assert len(shares) == parts and sum(shares) == total and max(shares) - min(shares) <= 1
    assert focus_measure.shares(None, 3) is None


def test_the_input_factor_needs_a_billed_figure() -> None:
    assert focus_measure.input_factor(100, 150) == 1.5
    assert focus_measure.input_factor(100, None) is None
    assert focus_measure.input_factor(None, 150) is None


async def test_the_report_holds_no_text_word_ids_or_fingerprints(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    await seeded(admin, seed, h, "zzsecretword zzclear", "zz zz")
    await run(h)
    async with h.worker_db.job(h.case_id) as conn:
        text = focus_measure.render(*await focus_read_repo.measurements(conn, h.case_id))
    assert "screened_at" in text and "not measured" in text
    assert "zz" not in text
    assert re.search(r"\bp?\d*w\d+\b", text) is None, "no word id"
    assert re.search(r"[0-9a-f]{8}-?[0-9a-f]{4}", text) is None, "no id or fingerprint"


def test_a_recorded_run_says_what_cannot_be_measured_on_recordings() -> None:
    row: dict[str, Any] = dict.fromkeys(
        ("thinking_tokens",), None
    ) | {
        "job": 1, "entries": 3, "issues": 1, "calls": 1, "input_tokens": 777, "output_tokens": 555,
        "estimated_input_tokens": 300, "limiter_wait_ms": 4444, "rate_limited": 0, "wall_ms": 8888,
    }  # fmt: skip
    text = focus_measure.render([], [row], recorded=True)
    cells = [cell.strip() for cell in text.splitlines()[-1].split("|")[1:-1]]
    unmeasurable = "not measurable on recordings"
    assert cells == ["1", "3", "1", "1", *[unmeasurable] * 3, "300", *[unmeasurable] * 6]
