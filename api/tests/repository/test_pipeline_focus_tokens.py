"""Slice A, P2a: what each batch of the AI read of focused review cost. Counts, tokens and milliseconds only.
Words are made up; the model is a stand-in."""

# ruff: noqa: F811  (the fixtures are imported from the read job's tests and named again as arguments)
from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelUnavailable, ServiceBusy
from tests.repository.test_pipeline_focus_job import focus_on, run  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    freeze,
    h,
    reader,
    recorded,
    storage,
)
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]


def batch_rows(admin: psycopg.Connection, h: Any) -> list[dict[str, Any]]:
    cur = admin.execute(
        "select u.* from app.focus_batch_usage u join app.jobs j on j.id = u.job_id where j.case_id = %s order by u.at",
        (h.case_id,),
    )
    assert cur.description is not None
    names = [c.name for c in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


async def seeded(admin: psycopg.Connection, seed: Seed, h: Any, count: int) -> None:
    rows = Dated(admin, seed, h)
    for _ in range(count):
        await rows.entry("zz zz")
    freeze(admin, h)


async def test_every_batch_row_holds_input_output_entries_issues_wait_and_429_count(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await seeded(admin, seed, h, 3)
    reader.script = [ServiceBusy()]
    await run(h)
    [row] = batch_rows(admin, h)
    assert (row["entries"], row["issues"], row["calls"]) == (3, 1, 1)
    assert (row["input_tokens"], row["output_tokens"]) == (10, 5)
    assert row["rate_limited"] == 1
    assert row["limiter_wait_ms"] >= 0 and row["wall_ms"] >= row["limiter_wait_ms"]
    assert row["estimated_input_tokens"] > 0


async def test_thinking_tokens_are_null_not_zero_when_the_provider_gives_none(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    await seeded(admin, seed, h, 1)
    await run(h)
    [row] = batch_rows(admin, h)
    assert row["thinking_tokens"] is None


async def test_a_batch_with_no_answer_has_null_tokens(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await seeded(admin, seed, h, 1)
    reader.script = [ModelUnavailable("zz")] * 10
    await run(h)
    [row] = batch_rows(admin, h)
    assert (row["calls"], row["input_tokens"], row["output_tokens"]) == (0, None, None)


async def test_the_api_role_cannot_write_a_measurement(h: Any, admin: psycopg.Connection) -> None:
    for table in ("focus_job_marks", "focus_batch_usage"):
        for right in ("insert", "update", "delete"):
            found = admin.execute("select has_table_privilege('app_api', %s, %s)", (f"app.{table}", right)).fetchone()
            assert found == (False,), f"{table} {right}"


async def test_the_report_over_a_recorded_answer(h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader) -> None:
    """The run `evals/focus-measurement.md` reports (`-s` prints its case id for the command)."""
    await seeded(admin, seed, h, 2)
    reader.script = [recorded("valid")]
    await run(h)
    [row] = batch_rows(admin, h)
    assert (row["entries"], row["issues"], row["calls"]) == (2, 1, 1)
    print(f"case_id={h.case_id}")  # noqa: T201 - an id only
