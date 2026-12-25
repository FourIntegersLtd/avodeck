"""`undecided_finding_ids` (core/contracts/findings.py): the "things to look at" that nobody has decided, read by the
slices that wait for them (the report's final check and signing). Slice D's Today item counts the same ones.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.contracts.findings import undecided_finding_ids
from app.core.contracts.today import CaseCard
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import FIXTURE_PACKS, Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def found(admin: psycopg.Connection, case: uuid.UUID, *, minutes_ago: int = 0) -> uuid.UUID:
    """What a run of the checks writes: an open finding with no decision."""
    row = admin.execute(
        "insert into app.findings (case_id, check_key, rule, evidence_fact_ids, pack_version, created_at)"
        " values (%s, 'zz_check', 'zz_rule', array[gen_random_uuid()], 'zz@1', now() - make_interval(mins => %s))"
        " returning id",
        (case, minutes_ago),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def decide(
    admin: psycopg.Connection, expert: uuid.UUID, finding: uuid.UUID, decision: str, reason: str | None = None
) -> None:
    """The database refuses a decision that has no person."""
    with admin.transaction():
        admin.execute("select set_config('app.person_id', %s, true)", (str(expert),))
        admin.execute("update app.findings set decision = %s, reason = %s where id = %s", (decision, reason, finding))


def run_again(admin: psycopg.Connection, finding: uuid.UUID, status: str) -> None:
    """A later run of the checks no longer finds it (`gone`), or finds it again (`open`)."""
    admin.execute("update app.findings set status = %s where id = %s", (status, finding))


async def undecided(api_db: Database, person: uuid.UUID, case: uuid.UUID) -> list[uuid.UUID]:
    async with api_db.request(scope_for(person)) as conn:
        await conn.execute("set transaction read only")
        return await undecided_finding_ids(conn, case)


async def test_it_lists_the_ones_nobody_has_decided_oldest_first(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    org = seed.org(members={expert: "expert"})
    case, other = seed.case(org, expert), seed.case(org, expert)
    assert await undecided(api_db, expert, case) == []

    newest, oldest, middle = (found(admin, case, minutes_ago=m) for m in (1, 30, 10))
    elsewhere = found(admin, other)
    assert await undecided(api_db, expert, case) == [oldest, middle, newest]

    decide(admin, expert, middle, "relevant")
    assert await undecided(api_db, expert, case) == [oldest, newest]
    decide(admin, expert, oldest, "not_relevant", "zz reason")
    decide(admin, expert, newest, "explained_elsewhere", "zz reason")
    assert await undecided(api_db, expert, case) == []
    assert await undecided(api_db, expert, other) == [elsewhere]


async def test_one_no_longer_found_is_left_out_until_a_run_finds_it_again(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "expert"}), expert)
    waiting, decided = found(admin, case, minutes_ago=2), found(admin, case, minutes_ago=1)
    decide(admin, expert, decided, "relevant")
    for finding in (waiting, decided):
        run_again(admin, finding, "gone")
    assert await undecided(api_db, expert, case) == []
    for finding in (waiting, decided):
        run_again(admin, finding, "open")
    assert await undecided(api_db, expert, case) == [waiting], "a decision is kept when the finding comes back"


async def test_only_those_who_may_see_the_records_are_told(
    api_db: Database, worker_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert, manager, assistant = seed.person(), seed.person(), seed.person()
    org = seed.org(members={expert: "expert", manager: "owner", assistant: "assistant"})
    case = seed.case(org, expert, members={assistant: "assistant"})
    other = seed.case(org, expert)
    finding = found(admin, case)

    assert await undecided(api_db, expert, case) == [finding]
    assert await undecided(api_db, assistant, case) == [finding]
    assert await undecided(api_db, manager, case) == []  # runs the team, may not see the records
    assert await undecided(api_db, seed.person(), case) == []  # a stranger
    async with worker_db.job(case) as conn:
        assert await undecided_finding_ids(conn, case) == [finding]
    async with worker_db.job(other) as conn:
        assert await undecided_finding_ids(conn, case) == []


async def test_today_counts_the_same_ones(api_db: Database, admin: psycopg.Connection, seed: Seed) -> None:
    """One rule for "undecided": the expert is never told to decide fewer than signing waits for, or more."""
    from app.features.understand.today import things_to_look_at

    expert = seed.person()
    org = seed.org(members={expert: "expert"})
    case = seed.case(org, expert)
    waiting = {found(admin, case), found(admin, case)}
    decide(admin, expert, found(admin, case), "relevant")
    run_again(admin, found(admin, case), "gone")
    card = CaseCard(
        case_id=case,
        label="Case A",
        organisation_id=org,
        organisation_name=None,
        organisation_kind=None,
        status="active",
        stage=None,
        due_date=None,
        party_role=None,
        jurisdiction=FIXTURE_PACKS["jurisdiction"],
        case_type=FIXTURE_PACKS["case_type"],
        specialty=FIXTURE_PACKS["specialty"],
        your_role=None,
        on_hold=False,
    )
    async with api_db.request(scope_for(expert)) as conn:
        [item] = await things_to_look_at(conn, [card])
        assert set(await undecided_finding_ids(conn, case)) == waiting
    assert item.count == len(waiting)
