"""One lock order for the jobs of sibling cases on a bundle. Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import psycopg
import pytest
from psycopg import AsyncConnection

from app.features.pipeline.repo import batch_write_allowed
from tests.repository.test_foundation_page_states_contract import sibling_of, worker, world
from tests.repository.test_pipeline_batches_support import add_batch, add_run, make_job
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.seed import Seed

__all__ = ["world"]

_INSERT = "insert into app.facts (case_id, page_id, kind, value, word_ids) values (%s, %s, 'zz_result', 'x', '{w1}')"

Step = Callable[[AsyncConnection], Awaitable[object]]


def insert(case: uuid.UUID, page: uuid.UUID) -> Step:
    async def step(conn: AsyncConnection) -> None:
        await conn.execute(_INSERT, (case, page))

    return step


def move(page: uuid.UUID) -> Step:
    async def step(conn: AsyncConnection) -> None:
        from app.core.contracts import page_states as contract

        await contract.advance_page(conn, page, "words_available")

    return step


def touch(page: uuid.UUID) -> Step:
    """The page write that follows the facts in the pipeline's store step."""

    async def step(conn: AsyncConnection) -> None:
        await conn.execute("update app.pages set language = 'zz' where id = %s", (page,))

    return step


def record(case: uuid.UUID) -> Step:
    async def step(conn: AsyncConnection) -> None:
        from app.core.contracts import page_states as contract

        await contract.record_revision(conn, case)

    return step


@pytest.fixture
def jobs(admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID]) -> dict[str, uuid.UUID]:
    """Two progressive cases on one bundle of two pages; `low` is first in id order."""
    low, high = sorted([world["case"], sibling_of(admin, seed, world["case"])])
    admin.execute("update app.cases set processing_state = 'extracting' where id = any(%s)", ([low, high],))
    doc = admin.execute("select document_id from app.pages where id = %s", (world["page"],)).fetchone()
    assert doc is not None
    second = seed.page(world["case"], doc[0], 2)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', 'x'::bytea, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
        " from app.pages where id = %s",
        (second,),
    )
    return {"low": low, "high": high, "one": world["page"], "two": second}


async def both_commit(
    worker_dsn: str,
    admin_dsn: str,
    first: tuple[uuid.UUID, Step, Step],
    other: tuple[uuid.UUID, list[Step]],
) -> None:
    """`first` takes its first step, `other` runs until it ends or waits, then `first` goes on."""
    case, before, after = first
    async with worker(worker_dsn, case) as one, worker(worker_dsn, other[0]) as two:
        for conn in (one, two):
            await conn.execute("set lock_timeout = '20s'")
            await conn.commit()
        await before(one)

        async def run_other() -> None:
            for step in other[1]:
                await step(two)
            await two.commit()

        running = asyncio.create_task(run_other())
        assert await queued_behind_a_lock(running, admin_dsn)
        await after(one)
        await one.commit()
        await running


@pytest.mark.anyio
async def test_storing_facts_while_a_sibling_moves_the_page_does_not_deadlock(
    admin_dsn: str, worker_dsn: str, jobs: dict[str, uuid.UUID]
) -> None:
    case, page = jobs["low"], jobs["one"]
    await both_commit(worker_dsn, admin_dsn, (case, insert(case, page), touch(page)), (jobs["high"], [move(page)]))


@pytest.mark.anyio
async def test_sibling_jobs_that_write_facts_then_move_pages_both_commit(
    admin_dsn: str, worker_dsn: str, jobs: dict[str, uuid.UUID]
) -> None:
    low, high = jobs["low"], jobs["high"]
    await both_commit(
        worker_dsn,
        admin_dsn,
        (low, insert(low, jobs["one"]), move(jobs["one"])),
        (high, [insert(high, jobs["two"]), move(jobs["two"])]),
    )


@pytest.mark.anyio
async def test_a_job_that_records_a_revision_then_moves_a_page_takes_the_same_order(
    admin_dsn: str, worker_dsn: str, jobs: dict[str, uuid.UUID]
) -> None:
    low, high = jobs["low"], jobs["high"]
    await both_commit(worker_dsn, admin_dsn, (high, record(high), move(jobs["one"])), (low, [move(jobs["two"])]))


@pytest.mark.anyio
async def test_a_job_that_updates_a_page_before_its_facts_takes_the_same_order(
    admin_dsn: str, worker_dsn: str, jobs: dict[str, uuid.UUID]
) -> None:
    """The steps that read a page again and that link a split page: the page row first, then the facts."""
    low, high, page = jobs["low"], jobs["high"], jobs["one"]
    await both_commit(
        worker_dsn, admin_dsn, (low, touch(page), insert(low, page)), (high, [insert(high, page), touch(page)])
    )


@pytest.mark.anyio
async def test_a_page_batch_that_holds_its_page_before_its_facts_takes_the_same_order(
    admin: psycopg.Connection, admin_dsn: str, worker_dsn: str, seed: Seed, jobs: dict[str, uuid.UUID]
) -> None:
    low, high, page = jobs["low"], jobs["high"], jobs["one"]
    parent = make_job(admin, seed, low, kind="process_bundle")
    batch = add_batch(admin, add_run(admin, low, parent), low, 0)

    async def allowed(conn: AsyncConnection) -> None:
        assert await batch_write_allowed(conn, batch, page)

    await both_commit(
        worker_dsn, admin_dsn, (low, allowed, insert(low, page)), (high, [insert(high, page), touch(page)])
    )


def test_a_job_that_updates_a_page_takes_no_revision_lock_on_a_case_not_processed_progressively(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        conn.execute("update app.pages set language = 'zz' where id = %s", (world["page"],))
        held = conn.execute(
            "select count(*) from pg_locks where locktype = 'advisory' and pid = pg_backend_pid()"
        ).fetchone()
    assert held == (0,)


def test_a_job_cannot_move_a_page_out_of_turn_through_a_definer_function(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    """The guard's exception is for the migration role's own session, not for a function it owns."""
    admin.execute(
        "create function app.zz_jump(p uuid) returns void language sql security definer set search_path = '' as"
        " $$ update app.pages set state = 'extracted' where id = p $$"
    )
    try:
        admin.execute("alter function app.zz_jump(uuid) owner to app_migrator")
        admin.execute("grant execute on function app.zz_jump(uuid) to app_worker")
        with psycopg.connect(worker_dsn) as conn:
            conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
            with pytest.raises(psycopg.Error) as err:
                conn.execute("select app.zz_jump(%s)", (world["page"],))
        assert err.value.sqlstate == "AV409"
    finally:
        admin.execute("drop function app.zz_jump(uuid)")
