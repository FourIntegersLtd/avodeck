"""The shared contract on the review tables (`core/contracts/review_obligations`, ninth review 2.5 and 4.3).
Ids and made-up rows only."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import sql

from app.core.contracts.review_obligations import OpenObligation, ledger_state, open_obligations
from app.core.db import Database
from tests.repository.test_pipeline_focus_job import choose, focus_on  # noqa: F401 - a fixture
from tests.repository.test_pipeline_review_ledger import h, read, storage  # noqa: F401 - fixtures
from tests.repository.test_pipeline_support import Harness
from tests.support.case_rows import CaseWorld, fill_every_case_table
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.review_rows import add_read, new_page_version, owe, stamp_basis
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

# The jobs after which the pipeline reconciles a case, and the sort that changes what is core.
RUN_KINDS = (
    "process_bundle",
    "process_pages",
    "reprocess_case",
    "retry_unread_pages",
    "extract_entries",
    "score_focus",
)


@pytest.fixture
def made(seed: Seed) -> tuple[uuid.UUID, uuid.UUID]:
    expert = seed.person()
    return seed.case(seed.org(members={expert: "owner"}), expert), expert


def ledger(
    admin: psycopg.Connection, case: uuid.UUID, *, reconciled: bool = True, total: int = 3, done: int = 3
) -> None:
    admin.execute(
        "insert into app.case_review_ledgers (case_id, initialised_at, reconciled_at, pages_total, pages_versioned,"
        " pages_reconciled) values (%s, now(), case when %s then now() - interval '1 hour' end, %s, %s, %s)",
        (case, reconciled, total, total, done),
    )
    stamp_basis(admin, case)


def finished_job(admin: psycopg.Connection, seed: Seed, case: uuid.UUID, kind: str, ago: str = "1 minute") -> None:
    job = seed.job(case, kind=kind)
    for status in ("running", "done"):
        admin.execute("update app.jobs set status = %s where id = %s", (status, job))
    admin.execute("update app.jobs set finished_at = now() - %s::interval where id = %s", (ago, job))


async def reconciled(api_db: Database, case: uuid.UUID, person: uuid.UUID) -> bool:
    async with api_db.request(scope_for(person)) as conn:
        return await ledger_state(conn, case)


async def test_a_reconciled_ledger_with_no_later_run_is_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    ledger(admin, case)
    assert await reconciled(api_db, case, expert) is True


async def test_a_case_with_no_ledger_row_is_not_reconciled(api_db: Database, made: tuple[uuid.UUID, uuid.UUID]) -> None:
    case, expert = made
    assert await reconciled(api_db, case, expert) is False


async def test_a_ledger_never_reconciled_is_not_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    ledger(admin, case, reconciled=False)
    assert await reconciled(api_db, case, expert) is False


async def test_a_ledger_with_pages_left_over_is_not_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    ledger(admin, case, total=3, done=2)
    assert await reconciled(api_db, case, expert) is False


@pytest.mark.parametrize("kind", RUN_KINDS)
async def test_a_run_finished_since_reconciliation_makes_it_not_reconciled(
    api_db: Database, admin: psycopg.Connection, seed: Seed, made: tuple[uuid.UUID, uuid.UUID], kind: str
) -> None:
    case, expert = made
    ledger(admin, case)
    finished_job(admin, seed, case, kind)
    assert await reconciled(api_db, case, expert) is False


async def test_what_finished_before_or_changes_no_pages_leaves_it_reconciled(
    api_db: Database, admin: psycopg.Connection, seed: Seed, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    ledger(admin, case)
    finished_job(admin, seed, case, "process_bundle", ago="2 hours")
    finished_job(admin, seed, case, "compare_copies")  # the reconciliation itself
    seed.job(case, kind="process_bundle")  # still to run
    other = seed.case(seed.org(members={expert: "owner"}), expert)
    finished_job(admin, seed, other, "process_bundle")
    assert await reconciled(api_db, case, expert) is True


# Migration 0188: reconciled means reconciled under today's answer to what is core -------------------------------

PERIOD: dict[str, object] = {"issues": [], "terms": [], "period_start": "2019-01-01", "period_end": "2019-12-31"}


def switch(admin: psycopg.Connection, case: uuid.UUID, on: bool) -> None:
    choose(admin, case, on)


@pytest.mark.usefixtures("focus_on")
@pytest.mark.parametrize("on", [True, False], ids=["switched on", "switched off"])
async def test_a_case_switched_since_it_was_reconciled_is_not_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID], on: bool
) -> None:
    case, expert = made
    add_focus_version(admin, case, 1, expert, PERIOD)
    switch(admin, case, not on)
    ledger(admin, case)
    assert await reconciled(api_db, case, expert) is True
    switch(admin, case, on)
    assert await reconciled(api_db, case, expert) is False
    stamp_basis(admin, case)
    assert await reconciled(api_db, case, expert) is True


async def test_the_staff_flag_switching_on_leaves_it_not_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    add_focus_version(admin, case, 1, expert, PERIOD)
    switch(admin, case, True)
    ledger(admin, case)  # the flag is off
    assert await reconciled(api_db, case, expert) is True
    admin.execute("insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)")
    try:
        assert await reconciled(api_db, case, expert) is False
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


async def test_a_ledger_from_before_the_column_is_not_trusted(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    admin.execute(
        "insert into app.case_review_ledgers (case_id, initialised_at, reconciled_at, pages_total, pages_versioned,"
        " pages_reconciled) values (%s, now(), now(), 3, 3, 3)",
        (case,),
    )
    assert await reconciled(api_db, case, expert) is False


@pytest.mark.usefixtures("focus_on")
async def test_with_focused_review_on_and_no_period_it_is_never_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    switch(admin, case, True)
    ledger(admin, case)
    assert await reconciled(api_db, case, expert) is False


@pytest.mark.usefixtures("focus_on")
async def test_a_new_period_or_new_always_core_rules_leave_it_not_reconciled(
    api_db: Database, admin: psycopg.Connection, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    switch(admin, case, True)
    add_focus_version(admin, case, 1, expert, PERIOD)
    ledger(admin, case)
    assert await reconciled(api_db, case, expert) is True
    add_focus_version(admin, case, 2, expert, {**PERIOD, "period_start": "2018-01-01"})
    assert await reconciled(api_db, case, expert) is False
    stamp_basis(admin, case)
    assert await reconciled(api_db, case, expert) is True
    admin.execute(  # worked out under what the pack always showed before
        "update app.case_review_ledgers set core_basis = regexp_replace(core_basis, '[^:]*$', 'zz_old_rules')"
        " where case_id = %s",
        (case,),
    )
    assert await reconciled(api_db, case, expert) is False


REVIEW_TABLES = (
    "page_source_versions",
    "page_text_versions",
    "page_review_obligations",
    "page_review_obligation_transfers",
    "page_review_dispositions",
    "case_review_ledgers",
    "focus_runs",
    "focus_run_events",
    "focus_run_results",
)


async def test_the_api_reads_the_review_tables_of_a_case_the_person_can_see_and_no_other(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "owner"})
    world = CaseWorld(seed.case(org, expert, status="served"), expert, org)
    fill_every_case_table(admin, seed, world)
    stranger = seed.person()
    seed.org(kind="personal", members={stranger: "owner"})

    async def seen(person: uuid.UUID) -> dict[str, bool]:
        found = {}
        async with api_db.request(scope_for(person)) as conn:
            for table in REVIEW_TABLES:
                cur = await conn.execute(
                    sql.SQL("select exists (select 1 from app.{} where case_id = %s)").format(sql.Identifier(table)),
                    (world.case,),
                )
                row = await cur.fetchone()
                found[table] = bool(row and row[0])
        return found

    assert await seen(expert) == dict.fromkeys(REVIEW_TABLES, True)
    assert await seen(stranger) == dict.fromkeys(REVIEW_TABLES, False)


# A run's own end ------------------------------------------------------------------------------------------------


async def test_the_job_that_reconciled_ends_after_it_and_does_not_count(
    api_db: Database, admin: psycopg.Connection, seed: Seed, made: tuple[uuid.UUID, uuid.UUID]
) -> None:
    case, expert = made
    ledger(admin, case)
    job = seed.job(case, kind="process_bundle")
    for status in ("running", "done"):
        admin.execute("update app.jobs set status = %s where id = %s", (status, job))
    admin.execute("update app.jobs set finished_at = now() where id = %s", (job,))
    admin.execute("update app.case_review_ledgers set reconciled_job_id = %s where case_id = %s", (job, case))
    assert await reconciled(api_db, case, expert) is True
    finished_job(admin, seed, case, "process_pages")
    assert await reconciled(api_db, case, expert) is False


async def test_a_bundle_run_to_its_end_is_reconciled(api_db: Database, h: Harness) -> None:  # noqa: F811
    await read(h)
    assert await reconciled(api_db, h.case_id, h.expert) is True


# The open obligations (ninth review 2.5, 3.4) --------------------------------------------------------------------


async def open_for(api_db: Database, case: uuid.UUID, person: uuid.UUID) -> list[OpenObligation]:
    async with api_db.request(scope_for(person)) as conn:
        return await open_obligations(conn, case)


async def test_each_way_an_obligation_stays_open_or_ends(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert, second, support, custodian = (seed.person() for _ in range(4))
    org = seed.org(kind="team", members={expert: "owner", second: "expert"})
    case = seed.case(org, expert, members={second: "co_expert"})
    document = seed.document(case)
    pages = {n: seed.page(case, document, n) for n in range(1, 10)}
    versions = {n: new_page_version(admin, case, page) for n, page in pages.items()}

    def owed(n: int) -> uuid.UUID:
        return owe(admin, case, pages[n], versions[n])

    untouched = owed(1)
    satisfied = owed(2)
    add_read(admin, case, pages[2], expert, versions[2])
    by_others = owed(3)
    for person in (second, support, custodian):  # a second blind-read role, support and a custodian end nothing
        add_read(admin, case, pages[3], person, versions[3])
    removed = owed(4)  # stays open here: removing a page has its own test
    moved_from, moved_to = owed(5), owe(admin, case, pages[6], versions[6])
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'carried_to_new_version')",
        (case, moved_from, moved_to),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (moved_from, case),
    )
    legacy = owed(7)
    add_read(admin, case, pages[7], expert, None)
    read_before = versions[8]
    add_read(admin, case, pages[8], expert, read_before)
    versions[8] = new_page_version(admin, case, pages[8])
    stale_read = owed(8)
    other = seed.case(org, expert)
    elsewhere = seed.page(other, seed.document(other), 1)
    owe(admin, other, elsewhere, new_page_version(admin, other, elsewhere))

    found = await open_for(api_db, case, expert)
    assert [(o.obligation_id, o.page_no) for o in found] == [
        (untouched, 1),
        (by_others, 3),
        (removed, 4),
        (moved_to, 6),
        (legacy, 7),
        (stale_read, 8),
    ]
    assert satisfied not in {o.obligation_id for o in found}
    first = found[0]
    assert (first.page_id, first.source_version_id, first.origin, first.label_key) == (
        pages[1],
        versions[1],
        "core",
        "period",
    )


async def test_a_page_the_named_expert_removed_is_not_open(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    gone = owe(admin, case, page, new_page_version(admin, case, page))
    assert [o.obligation_id for o in await open_for(api_db, case, expert)] == [gone]
    seed.session(expert)
    async with api_db.request(scope_for(expert)) as conn:
        await conn.execute(
            "insert into app.page_review_dispositions (obligation_id, case_id, kind, by_person_id)"
            " values (%s, %s, 'page_removed', %s)",
            (gone, case, expert),
        )
    assert await open_for(api_db, case, expert) == []


async def test_a_read_made_before_the_person_was_the_named_expert_ends_nothing(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    """It does not count for citing, so the obligation is still theirs to end."""
    first, second = seed.person(), seed.person()
    case = seed.case(seed.org(kind="team", members={first: "owner", second: "expert"}), first)
    seed.case_member(case, second, "co_expert", added_by=first)
    page = seed.page(case, seed.document(case), 1)
    version = new_page_version(admin, case, page)
    owed = owe(admin, case, page, version)
    add_read(admin, case, page, second, version)
    admin.execute("update app.cases set named_expert_id = %s where id = %s", (second, case))
    assert [o.obligation_id for o in await open_for(api_db, case, second)] == [owed]
    add_read(admin, case, page, second, version)
    assert await open_for(api_db, case, second) == []
