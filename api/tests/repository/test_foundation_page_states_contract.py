"""`core/contracts/page_states.py`: what the streaming, reader and report packages build on."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.facts import citable_facts
from app.core.contracts.reading import PageReads
from tests.support.contracts import add_fact
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.seed import Seed


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, uuid.UUID]:
    w = {"expert": seed.person()}
    org = seed.org(kind="team", members={w["expert"]: "owner"})
    w["case"] = seed.case(org, w["expert"])
    w["page"] = seed.page(w["case"], seed.document(w["case"]), 1)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', 'x'::bytea, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
        " from app.pages where id = %s",
        (w["page"],),
    )
    return w


@asynccontextmanager
async def worker(dsn: str, case: uuid.UUID) -> AsyncIterator[AsyncConnection]:
    async with await AsyncConnection.connect(dsn) as conn:
        await conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        await conn.commit()
        yield conn


@asynccontextmanager
async def person(dsn: str, who: uuid.UUID) -> AsyncIterator[AsyncConnection]:
    async with await AsyncConnection.connect(dsn) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(who),))
        await conn.commit()
        yield conn


@pytest.mark.anyio
async def test_advancing_a_page_moves_it_and_raises_the_revision(worker_dsn: str, world: dict[str, uuid.UUID]) -> None:
    from app.core.contracts import page_states as contract

    case, page = world["case"], world["page"]
    async with worker(worker_dsn, case) as conn:
        assert (await contract.current_revision(conn, case)).number == 0
        await contract.advance_page(conn, page, "words_available")
        first = await contract.current_revision(conn, case)
        await contract.advance_page(conn, page, "failed", "extraction_failed")
        second = await contract.current_revision(conn, case)
        [state] = await contract.page_states(conn, case)
    assert (first.number, second.number) == (1, 2)
    assert first.hash != second.hash and len(second.hash) == 64
    assert (state.page_no, state.state, state.reason) == (1, "failed", "extraction_failed")


@pytest.mark.anyio
async def test_the_hash_covers_facts_and_regions(worker_dsn: str, world: dict[str, uuid.UUID]) -> None:
    from app.core.contracts import page_states as contract

    case, page = world["case"], world["page"]
    async with worker(worker_dsn, case) as conn:
        empty = await contract.record_revision(conn, case)
        await conn.execute(
            "insert into app.facts (case_id, page_id, kind, value, word_ids) values (%s, %s, 'zz_result', 'x', '{w1}')",
            (case, page),
        )
        with_fact = await contract.record_revision(conn, case)
        await conn.execute(
            "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'struck')", (page,)
        )
        with_region = await contract.record_revision(conn, case)
        again = await contract.record_revision(conn, case)
        [region] = await contract.page_regions(conn, page)
    assert len({empty.hash, with_fact.hash, with_region.hash}) == 3
    assert again.hash == with_region.hash and again.number == with_region.number + 1
    assert (region.word_ids, region.reason) == (["w1"], "struck")


@pytest.mark.anyio
async def test_the_processing_state_is_set_without_touching_the_status(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts import page_states as contract

    async with worker(worker_dsn, world["case"]) as conn:
        await contract.set_processing_state(conn, world["case"], "pages_available")
    row = admin.execute("select processing_state, status from app.cases where id = %s", (world["case"],)).fetchone()
    assert row == ("pages_available", "draft")


@pytest.mark.anyio
async def test_two_changes_at_once_get_two_revision_numbers(worker_dsn: str, world: dict[str, uuid.UUID]) -> None:
    from app.core.contracts import page_states as contract

    case = world["case"]
    async with worker(worker_dsn, case) as one, worker(worker_dsn, case) as two:
        first = await contract.record_revision(one, case)
        waiting = asyncio.create_task(contract.record_revision(two, case))
        done, _ = await asyncio.wait({waiting}, timeout=0.5)
        assert not done, "the second waits for the first to commit"
        await one.commit()
        second = await asyncio.wait_for(waiting, 5)
        await two.commit()
    assert sorted([first.number, second.number]) == [1, 2]


@pytest.mark.anyio
async def test_a_locked_revision_cannot_move(api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID]) -> None:
    from app.core.contracts import page_states as contract

    case = world["case"]
    async with person(api_dsn, world["expert"]) as signer, worker(worker_dsn, case) as job:
        held = await contract.current_revision(signer, case, lock=True)
        change = asyncio.create_task(contract.record_revision(job, case))
        done, _ = await asyncio.wait({change}, timeout=0.5)
        assert not done
        assert (await contract.current_revision(signer, case)).number == held.number
        await signer.commit()
        assert (await asyncio.wait_for(change, 5)).number == held.number + 1


@pytest.mark.parametrize("item", ["incomplete", "conflict", "possible_duplicate", "late"])
@pytest.mark.anyio
async def test_a_fact_needing_resolution_cannot_be_cited_or_verified(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID], item: str
) -> None:
    case, page, expert = world["case"], world["page"], world["expert"]
    clear = add_fact(admin, case, page, word_ids=["w1"], status="verified")
    held = add_fact(admin, case, page, word_ids=["w1"], status="verified")
    admin.execute("update app.facts set needs_resolution = array[%s] where id = %s", (item, held))
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (case, page, expert),
    )
    async with person(api_dsn, expert) as conn:
        assert [f.id for f in await citable_facts(conn, case, PageReads())] == [clear]
        with pytest.raises(psycopg.Error) as err:
            await conn.execute("update app.facts set status = 'edited' where id = %s", (held,))
    assert err.value.sqlstate == "AV409"


@pytest.mark.anyio
async def test_resolving_needs_the_event_which_the_reader_package_will_supply(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts import page_states as contract

    case, page, expert = world["case"], world["page"], world["expert"]
    fact = add_fact(admin, case, page, word_ids=["w1"])
    admin.execute("update app.facts set needs_resolution = '{conflict,late}' where id = %s", (fact,))
    async with person(api_dsn, expert) as conn:
        with pytest.raises(psycopg.Error) as err:
            await contract.resolve_fact(conn, fact, "conflict")
        assert err.value.sqlstate == "AV409"
    # Stand in for the reader's table: replace the hook, for this test only.
    original = admin.execute("select pg_get_functiondef('app.fact_resolution_settled(uuid, text)'::regprocedure)")
    definition = (original.fetchone() or ("",))[0]
    admin.execute(
        "create or replace function app.fact_resolution_settled(p_fact uuid, p_item text) returns boolean"
        " language sql stable set search_path = '' as $$ select p_item = 'conflict' $$"
    )
    try:
        async with person(api_dsn, expert) as conn:
            assert await contract.resolve_fact(conn, fact, "conflict") is True
            assert await contract.resolve_fact(conn, fact, "conflict") is False
            assert (await contract.current_revision(conn, case)).number == 1
    finally:
        admin.execute(definition)
    assert admin.execute("select needs_resolution from app.facts where id = %s", (fact,)).fetchone() == (["late"],)


def test_the_flag_is_off_by_default() -> None:
    from app.core.config import ConfigError, pipeline_progressive_ready

    assert pipeline_progressive_ready({}) is False
    assert pipeline_progressive_ready({"PIPELINE_PROGRESSIVE_READY": "1"}) is True
    with pytest.raises(ConfigError):
        pipeline_progressive_ready({"PIPELINE_PROGRESSIVE_READY": "maybe"})


def sibling_of(admin: psycopg.Connection, seed: Seed, case: uuid.UUID) -> uuid.UUID:
    """A second live case that reads the same bundle (ADR 0034)."""
    expert = seed.person()
    other = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (case, other),
    )
    return other


def chained(previous: str, *moves: tuple[uuid.UUID, str]) -> str:
    return hashlib.sha256("\n".join([previous, *(f"{p}:{s}" for p, s in moves)]).encode()).hexdigest()


def revisions(admin: psycopg.Connection, case: uuid.UUID) -> list[tuple[int, str]]:
    return admin.execute(  # type: ignore[return-value]
        "select number, hash from app.processing_revisions where case_id = %s order by number", (case,)
    ).fetchall()


@pytest.mark.anyio
async def test_moving_a_page_raises_the_revision_of_every_case_on_the_bundle(
    admin: psycopg.Connection, seed: Seed, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts import page_states as contract

    case, page = world["case"], world["page"]
    other = sibling_of(admin, seed, case)
    async with worker(worker_dsn, case) as conn:
        await contract.advance_page(conn, page, "words_available")
    expected = [(1, chained("", (page, "words_available")))]
    assert revisions(admin, case) == expected
    assert revisions(admin, other) == expected


@pytest.mark.anyio
async def test_a_job_records_moves_for_its_own_bundle_only(
    admin: psycopg.Connection, seed: Seed, worker_dsn: str, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    stranger = seed.person()
    elsewhere = seed.case(seed.org(kind="team", members={stranger: "owner"}), stranger)
    record = "select app.record_page_moves(%s::uuid[])"
    async with worker(worker_dsn, elsewhere) as conn:
        with pytest.raises(psycopg.Error) as err:
            await conn.execute(record, ([world["page"]],))
        assert err.value.sqlstate == "AV409"
    async with person(api_dsn, world["expert"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute(record, ([world["page"]],))
    assert revisions(admin, world["case"]) == []


@pytest.mark.anyio
async def test_a_batch_of_moves_makes_one_revision(
    admin: psycopg.Connection, seed: Seed, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts import page_states as contract

    case, first = world["case"], world["page"]
    doc = admin.execute("select document_id from app.pages where id = %s", (first,)).fetchone()
    assert doc is not None
    second = seed.page(case, doc[0], 2)
    async with worker(worker_dsn, case) as conn:
        await contract.advance_pages(conn, [])
        await contract.advance_pages(
            conn,
            [contract.PageMove(first, "words_available"), contract.PageMove(second, "failed", "ocr_failed")],
        )
        await contract.advance_page(conn, first, "extracted")
        states = [s.state for s in await contract.page_states(conn, case)]
    one = chained("", (first, "words_available"), (second, "failed"))
    assert revisions(admin, case) == [(1, one), (2, chained(one, (first, "extracted")))]
    assert states == ["extracted", "failed"]


@pytest.mark.anyio
async def test_writing_a_fact_and_moving_a_page_at_once_do_not_deadlock(
    admin: psycopg.Connection, admin_dsn: str, seed: Seed, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    """One order for the two locks (the revision's, then the page reads'), whoever writes first."""
    from app.core.contracts import page_states as contract

    case, page = world["case"], world["page"]
    doc = admin.execute("select document_id from app.pages where id = %s", (page,)).fetchone()
    assert doc is not None
    second = seed.page(case, doc[0], 2)
    admin.execute("update app.cases set processing_state = 'extracting' where id = %s", (case,))
    insert = (
        "insert into app.facts (case_id, page_id, kind, value, word_ids) values (%s, %s, 'zz_result', 'x', '{w1}')"
    )
    async with worker(worker_dsn, case) as one, worker(worker_dsn, case) as two:
        await one.execute(insert, (case, page))

        async def move_then_write() -> None:
            await contract.advance_page(two, second, "words_available")
            await two.execute(insert, (case, page))
            await two.commit()

        other = asyncio.create_task(move_then_write())
        assert await queued_behind_a_lock(other, admin_dsn)
        await contract.record_revision(one, case)
        await one.commit()
        await asyncio.wait_for(other, 10)
