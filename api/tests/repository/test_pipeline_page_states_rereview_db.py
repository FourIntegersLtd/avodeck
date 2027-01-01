"""Lock order between settling and reading, sibling cases, and held facts (P2s re-review). Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.fact_links import confirmed_links
from app.features.trial import repo as trial_repo
from tests.repository.test_foundation_page_states_contract import person, revisions, sibling_of, worker, world
from tests.support.case_rows import add_question
from tests.support.contracts import add_fact
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.seed import Seed

__all__ = ["world"]

_LOCK = "select pg_advisory_xact_lock(hashtextextended('processing_revision:' || %s::text, 0))"
_SET_VALUE = "update app.facts set value = 'y' where id = %s"


@pytest.fixture
def settled(admin: psycopg.Connection) -> Iterator[None]:
    """Stand in for the reader's table: every item has its event."""
    row = admin.execute("select pg_get_functiondef('app.fact_resolution_settled(uuid, text)'::regprocedure)")
    original = (row.fetchone() or ("",))[0]
    admin.execute(
        "create or replace function app.fact_resolution_settled(p_fact uuid, p_item text) returns boolean"
        " language sql stable set search_path = '' as $$ select true $$"
    )
    yield
    admin.execute(original)


def held_fact(admin: psycopg.Connection, world: dict[str, uuid.UUID], **kwargs: object) -> uuid.UUID:
    fact = add_fact(admin, world["case"], world["page"], word_ids=["w1"], **kwargs)
    admin.execute("update app.facts set needs_resolution = '{conflict}' where id = %s", (fact,))
    return fact


def items(admin: psycopg.Connection, fact: uuid.UUID) -> object:
    return (admin.execute("select needs_resolution from app.facts where id = %s", (fact,)).fetchone() or (None,))[0]


# --- lock order ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_resolving_while_a_job_writes_several_facts_does_not_deadlock(
    admin: psycopg.Connection, admin_dsn: str, api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID], settled: None
) -> None:
    from app.core.contracts import page_states as contract

    case = world["case"]
    first = add_fact(admin, case, world["page"], word_ids=["w1"])
    second = held_fact(admin, world)
    async with worker(worker_dsn, case) as job, person(api_dsn, world["expert"]) as expert:
        await contract.record_revision(job, case)
        await job.execute(_SET_VALUE, (first,))

        async def settle() -> None:
            assert await contract.resolve_fact(expert, second, "conflict") is True
            await expert.commit()

        settling = asyncio.create_task(settle())
        assert await queued_behind_a_lock(settling, admin_dsn)
        await job.execute(_SET_VALUE, (second,))
        await job.commit()
        await settling
    assert items(admin, second) == []


@pytest.mark.anyio
async def test_a_job_takes_the_revision_lock_before_it_locks_a_fact(
    admin: psycopg.Connection, admin_dsn: str, api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID], settled: None
) -> None:
    from app.core.contracts import page_states as contract

    case = world["case"]
    fact = held_fact(admin, world)
    admin.execute("update app.cases set processing_state = 'extracting' where id = %s", (case,))
    async with worker(worker_dsn, case) as job, person(api_dsn, world["expert"]) as expert:
        await expert.execute(_LOCK, (case,))

        async def write() -> None:
            await job.execute(_SET_VALUE, (fact,))
            await job.commit()

        writing = asyncio.create_task(write())
        assert await queued_behind_a_lock(writing, admin_dsn)
        assert await contract.resolve_fact(expert, fact, "conflict") is True
        await expert.commit()
        await writing


@pytest.mark.anyio
async def test_two_settlements_at_once_take_their_turns(
    admin: psycopg.Connection, admin_dsn: str, api_dsn: str, world: dict[str, uuid.UUID], settled: None
) -> None:
    from app.core.contracts import page_states as contract

    case = world["case"]
    first, second = held_fact(admin, world), held_fact(admin, world)
    async with person(api_dsn, world["expert"]) as one, person(api_dsn, world["expert"]) as two:
        await contract.current_revision(one, case, for_write=True)

        async def other() -> None:
            await contract.current_revision(two, case, for_write=True)
            assert await contract.resolve_fact(two, second, "conflict") is True
            await two.commit()

        settling = asyncio.create_task(other())
        assert await queued_behind_a_lock(settling, admin_dsn)
        assert await contract.resolve_fact(one, first, "conflict") is True
        await one.commit()
        await settling
        assert (await contract.current_revision(one, case)).number == 2


# --- regions and sibling cases ------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_region_raises_the_revision_of_every_case_on_the_bundle(
    admin: psycopg.Connection, api_dsn: str, worker_dsn: str, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts import page_states as contract

    case, other = world["case"], sibling_of(admin, seed, world["case"])
    async with worker(worker_dsn, case) as job:
        cur = await job.execute(
            "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'no_fact') returning id",
            (world["page"],),
        )
        region = (await cur.fetchone() or (None,))[0]
        assert region is not None
        await contract.record_region_changes(job, [region])
        await contract.record_region_changes(job, [])
        await job.commit()
        added = revisions(admin, other)
        await job.execute("update app.page_regions set superseded_at = now() where id = %s", (region,))
        await contract.record_region_changes(job, [region])
        await job.commit()
    assert [n for n, _ in added] == [1]
    assert [n for n, _ in revisions(admin, other)] == [1, 2] == [n for n, _ in revisions(admin, case)]
    assert len({digest for _, digest in revisions(admin, other)}) == 2
    async with person(api_dsn, world["expert"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await contract.record_region_changes(conn, [region])


# --- held facts ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_availability_of_a_held_fact_can_still_be_set(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    fact = held_fact(admin, world, status="verified")
    async with person(api_dsn, world["expert"]) as conn:
        await conn.execute("select app.set_fact_availability(%s, now(), 'expert')", (fact,))
        await conn.commit()
    row = admin.execute("select status, available_at is not null from app.facts where id = %s", (fact,)).fetchone()
    assert row == ("verified", True)


@pytest.mark.anyio
async def test_a_confirmed_link_to_a_held_fact_does_not_count(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    case = world["case"]
    clear = add_fact(admin, case, world["page"], word_ids=["w1"], status="verified")
    held = held_fact(admin, world, status="verified")
    question = add_question(admin, case)
    for fact in (clear, held):
        admin.execute(
            "insert into app.fact_question_links (case_id, fact_id, question_id, source, status, decided_by,"
            " decided_at) values (%s, %s, %s, 'expert', 'confirmed', %s, now())",
            (case, fact, question, world["expert"]),
        )
    async with person(api_dsn, world["expert"]) as conn:
        assert await confirmed_links(conn, case) == {question: {clear}}


@pytest.mark.anyio
async def test_a_held_fact_gives_the_concordance_no_document_date(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    case = world["case"]
    fact = add_fact(admin, case, world["page"], word_ids=["w1"], status="verified")
    admin.execute("update app.facts set event_date = '2020-01-02' where id = %s", (fact,))
    row = admin.execute(
        "insert into app.court_bundles (case_id, storage_path, sha256) values (%s, 'x', %s) returning id",
        (case, "0" * 64),
    ).fetchone()
    assert row is not None
    bundle = row[0]
    admin.execute(
        "insert into app.concordance (case_id, court_bundle_id, page_id, page_no, method)"
        " values (%s, %s, %s, 1, 'none')",
        (case, bundle, world["page"]),
    )

    async def dated(conn: AsyncConnection) -> object:
        [found] = await trial_repo.concordance(conn, bundle)
        return found["document_date"]

    async with person(api_dsn, world["expert"]) as conn:
        assert await dated(conn) is not None
        await conn.rollback()
        admin.execute("update app.facts set needs_resolution = '{conflict}' where id = %s", (fact,))
        assert await dated(conn) is None


# --- migrations ---------------------------------------------------------------------------------------


def test_the_migration_role_may_set_a_state_out_of_turn(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    with admin.transaction():
        admin.execute("set local role app_migrator")
        admin.execute("update app.pages set state = 'extracted' where id = %s", (world["page"],))


def test_the_backfill_leaves_the_page_guard_on_for_everyone_else() -> None:
    (path,) = (Path(__file__).parents[3] / "supabase" / "migrations").glob("0173_pipeline_*.sql")
    assert "disable trigger" not in path.read_text()
