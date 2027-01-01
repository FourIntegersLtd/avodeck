"""The shared contract on the review tables (`core/contracts/review_obligations`, ninth review 2.5 and 4.3).
Ids and made-up rows only."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import sql

from app.core.contracts.review_obligations import ledger_state
from app.core.db import Database
from tests.support.case_rows import CaseWorld, fill_every_case_table
from tests.support.db import scope_for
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
