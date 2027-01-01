"""Slice A, P2a: the marks and costs of a focus screening job when things do not go in order: an answer asked for
twice, a second job asking, a job that starts again, a measurement table that is locked. Words are made up; the model
is a stand-in."""

# ruff: noqa: F811  (the fixtures are imported from the read job's tests and named again as arguments)
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse, ServiceBusy
from app.core.ai.kit import AiKit
from app.core.jobs import JobContext
from app.features.pipeline import focus_read, focus_read_job, focus_read_repo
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
from tests.repository.test_pipeline_focus_tokens import batch_rows, seeded
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]


def screened_at(admin: psycopg.Connection, h: Any) -> list[Any]:
    found = admin.execute(
        "select m.screened_at from app.focus_job_marks m join app.jobs j on j.id = m.job_id where j.case_id = %s"
        " order by j.created_at",
        (h.case_id,),
    )
    return [row[0] for row in found.fetchall()]


def one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(focus_read, "MAX_ENTRIES", 1)
    monkeypatch.setattr(focus_read_job, "AT_ONCE", 1)


def before_call(monkeypatch: pytest.MonkeyPatch, reader: Reader, number: int, act: Callable[[], object]) -> None:
    """Runs `act` while the model is being asked for the `number`th time."""
    answer = reader.invoke

    async def invoke(request: ModelRequest) -> ModelResponse:
        if len(reader.requests) == number - 1:
            act()
        return await answer(request)

    monkeypatch.setattr(reader, "invoke", invoke)


@pytest.mark.parametrize("other", ["running", "done"])
async def test_an_entry_another_job_is_asking_about_on_its_last_try_is_not_screened_yet(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    one_by_one(monkeypatch)
    await seeded(admin, seed, h, 2)
    job, claimed = uuid.uuid4(), list[int]()
    reader.script = [recorded("unknown_reason")] * 2  # the first entry has no usable answer, and a try left

    def claimed_elsewhere() -> None:
        made = "insert into app.jobs (id, case_id, kind) values (%s, %s, 'read_focus_entries')"
        admin.execute(made, (job, h.case_id))
        for status in dict.fromkeys(("running", other)):
            admin.execute("update app.jobs set status = %s where id = %s", (status, job))
        done = admin.execute(
            "update app.focus_ai_reads set status = 'asking', times_asked = 2, batch_id = gen_random_uuid(),"
            " job_id = %s where case_id = %s and status = 'not_read'",
            (job, h.case_id),
        )
        claimed.append(done.rowcount)

    before_call(monkeypatch, reader, 3, claimed_elsewhere)
    progress = JobContext.progress

    async def then_the_other_ends(self: JobContext, pct: int, **kwargs: Any) -> None:
        if pct == 100:  # the last thing this job does, after its marks; the harness waits for every job to end
            admin.execute("update app.jobs set status = 'done' where id = %s and status = 'running'", (job,))
        await progress(self, pct, **kwargs)

    monkeypatch.setattr(JobContext, "progress", then_the_other_ends)
    await run(h)
    assert claimed == [1]
    [at] = screened_at(admin, h)  # the other job is made up and marks nothing
    assert (at is None) == (other == "running"), "a job that ended asks no more, so its last try is used"


async def test_an_entry_with_no_words_does_not_hold_the_mark_back_when_the_job_starts_again(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_by_one(monkeypatch)
    rows = Dated(admin, seed, h)
    empty, page = await rows.entry("zz")
    admin.execute("delete from app.ocr_words where page_id = %s", (page,))
    await rows.entry("zz zz")
    freeze(admin, h)
    keep, calls = focus_read_repo.store_batch, 0

    async def dies_once(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ConnectionError("zz")
        await keep(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "store_batch", dies_once)
    await run(h)
    row = admin.execute("select status, times_asked from app.focus_ai_reads where entry_id = %s", (empty,)).fetchone()
    assert row == ("not_eligible", 0) and calls == 3, "the job started again after the entry with no words was stored"
    assert screened_at(admin, h) != [None]


@pytest.mark.parametrize("script", ["asked_twice_by_the_kit", "second_ask_never_answered"])
async def test_the_estimate_covers_the_answers_that_were_billed_and_no_others(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, script: str
) -> None:
    await seeded(admin, seed, h, 2)
    calls = 1
    if script == "asked_twice_by_the_kit":
        reader.script, calls = [recorded("missing_entry")], 2  # broken as a whole: the kit asks again
    else:
        reader.script = [recorded("wrong_word_ids"), *[ServiceBusy()] * 50]
    await run(h)
    reader.script = []
    freeze(admin, h, number=2)
    await run(h)
    first, plain = batch_rows(admin, h)
    assert (first["entries"], first["calls"]) == (2, calls)
    assert (plain["entries"], plain["calls"]) == (2, 1)
    assert first["estimated_input_tokens"] == calls * plain["estimated_input_tokens"]


async def test_a_locked_measurement_table_does_not_hold_up_the_answers(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await seeded(admin, seed, h, 1)
    with admin.transaction():
        admin.execute("lock table app.focus_batch_usage, app.focus_job_marks in access exclusive mode")
        await asyncio.wait_for(run(h), 40)
    found = admin.execute("select status from app.focus_ai_reads where case_id = %s", (h.case_id,)).fetchall()
    assert found == [("read",)]
    assert batch_rows(admin, h) == []


async def test_an_answer_is_stored_before_its_cost(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []

    async def looks(*args: Any) -> None:
        found = admin.execute("select status from app.focus_ai_reads where case_id = %s", (h.case_id,))
        seen.extend(row[0] for row in found.fetchall())

    monkeypatch.setattr(focus_read_repo, "store_usage", looks)
    await seeded(admin, seed, h, 1)
    await run(h)
    assert seen == ["read"]


async def test_an_answer_that_could_not_be_stored_is_not_the_first_answer(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seeded(admin, seed, h, 1)
    before_call(
        monkeypatch,
        reader,
        1,
        lambda: admin.execute("update app.record_entries set last_n = 1 where page_id in (select id from app.pages"
                              " where bundle_id = (select bundle_id from app.cases where id = %s))", (h.case_id,)),
    )  # fmt: skip
    await run(h)
    assert len(reader.requests) >= 1
    found = admin.execute(
        "select m.first_ai_answer_at from app.focus_job_marks m join app.jobs j on j.id = m.job_id"
        " where j.case_id = %s order by j.created_at limit 1",
        (h.case_id,),
    ).fetchone()
    assert found == (None,)


async def test_the_wait_for_a_request_slot_is_timed(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempt = AiKit._slot_attempt

    async def slow(self: AiKit, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.06)
        return await attempt(self, *args, **kwargs)

    monkeypatch.setattr(AiKit, "_slot_attempt", slow)
    await seeded(admin, seed, h, 1)
    await run(h)
    [row] = batch_rows(admin, h)
    assert 60 <= row["limiter_wait_ms"] <= row["wall_ms"]


async def test_every_measurement_was_tried_when_none_could_be_written(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    tried: list[str] = []

    async def no_mark(conn: Any, job_id: Any, name: str, at: Any = None) -> None:
        tried.append(name)
        await conn.execute("select 1 / 0")

    async def no_usage(conn: Any, *args: Any) -> None:
        tried.append("usage")
        await conn.execute("select 1 / 0")

    monkeypatch.setattr(focus_read_repo, "mark", no_mark)
    monkeypatch.setattr(focus_read_repo, "store_usage", no_usage)
    await seeded(admin, seed, h, 1)
    await run(h)  # asserts both jobs are done
    assert sorted(tried) == ["first_ai_answer_at", "screened_at", "sorted_at", "usage"]


async def test_deleting_the_case_takes_its_measurements_with_it(
    h: Any, admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    await seeded(admin, seed, h, 1)
    await run(h)
    jobs = [r[0] for r in admin.execute("select id from app.jobs where case_id = %s", (h.case_id,)).fetchall()]
    count = (
        "select (select count(*) from app.focus_job_marks where job_id = any(%(jobs)s)),"
        " (select count(*) from app.focus_batch_usage where job_id = any(%(jobs)s))"
    )
    assert admin.execute(count, {"jobs": jobs}).fetchone() == (1, 1)
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, h.case_id))
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(h.case_id),))
        conn.execute("select app.purge_case(%s)", (h.case_id,))
    assert admin.execute(count, {"jobs": jobs}).fetchone() == (0, 0)
