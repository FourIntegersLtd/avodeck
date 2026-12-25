"""The expert's own choice of focused review (decision 0039, amended): beneath the staff flag `focus_filter`.

Focused review is on for a case only when the flag is on for the case's named expert AND the choice resolves to on:
the case's own row, which is written when the case is created from the named expert's account default (migration 0092,
finding BLOCKS-002 of 25 December 2026) and changed only by the case's own switch. One read contract
(`app.core.contracts.focus`) answers it for routes and jobs alike. The named expert records the case's choice (the
action `question.confirm`) and anyone who can see the case's content reads it; the account default is the person's
own and changes no case already made. Switching off keeps everything: nothing here deletes a row.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest

from app.core.contracts import focus
from app.core.contracts.replacement import create_replacement_case
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert, assistant, viewer, outsider = (seed.person() for _ in range(4))
    org = seed.org(kind="team", members={expert: "expert", assistant: "assistant", viewer: "expert"})
    seed.org(kind="personal", members={outsider: "owner"})
    case = seed.case(org, expert, status="active", members={assistant: "assistant", viewer: "viewer"})
    return {"expert": expert, "assistant": assistant, "viewer": viewer, "outsider": outsider, "case": case, "org": org}


def set_default(admin: psycopg.Connection, person: uuid.UUID, on: bool) -> None:
    admin.execute("update app.people set focus_review_default = %s where id = %s", (on, person))


def test_the_account_default_is_one_boolean_that_starts_off(admin: psycopg.Connection) -> None:
    row = admin.execute(
        "select data_type, is_nullable, column_default from information_schema.columns"
        " where table_schema = 'app' and table_name = 'people' and column_name = 'focus_review_default'"
    ).fetchone()
    assert row == ("boolean", "NO", "false")


def test_the_case_choice_records_who_set_it_and_when(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select column_name, data_type, is_nullable from information_schema.columns"
        " where table_schema = 'app' and table_name = 'focus_case_choices' order by column_name"
    ).fetchall()
    assert rows == [
        ("case_id", "uuid", "NO"),
        ("created_at", "timestamp with time zone", "NO"),
        ("enabled", "boolean", "NO"),
        ("set_at", "timestamp with time zone", "NO"),
        ("set_by", "uuid", "NO"),
    ]


async def test_it_is_off_when_the_staff_flag_is_off_whatever_the_choices_say(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    set_default(admin, world["expert"], True)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.set_case_choice(conn, world["case"], True) is not None
        state = await focus.case_focus(conn, world["case"])
        assert (state.flag_on, state.case_choice, state.account_default, state.on) == (False, True, True, False)
        assert await focus.on_for_case(conn, world["case"]) is False


def row(admin: psycopg.Connection, case: uuid.UUID) -> tuple[bool, uuid.UUID] | None:
    return admin.execute("select enabled, set_by from app.focus_case_choices where case_id = %s", (case,)).fetchone()


@pytest.mark.parametrize("default", [True, False])
async def test_a_new_case_keeps_the_account_default_it_was_created_with(
    default: bool, api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    """BLOCKS-002: flipping the account switch afterwards changes no case that exists already."""
    seed.flag("focus_filter", "person", world["expert"])
    set_default(admin, world["expert"], default)
    set_default(admin, world["viewer"], not default)  # only the named expert's counts
    case = seed.case(world["org"], world["expert"], status="active")
    assert row(admin, case) == (default, world["expert"])
    set_default(admin, world["expert"], not default)
    async with api_db.request(scope_for(world["expert"])) as conn:
        state = await focus.case_focus(conn, case)
        assert (state.flag_on, state.case_choice, state.account_default, state.on) == (
            True,
            default,
            not default,
            default,
        )
        await focus.set_case_choice(conn, case, not default)  # the case's own switch still changes it
        assert await focus.on_for_case(conn, case) is not default


async def test_a_replacement_case_starts_with_its_own_experts_default(
    api_db: Database, seed: Seed, admin: psycopg.Connection
) -> None:
    owner, leaving, taking_over = (seed.person() for _ in range(3))
    org = seed.org(kind="team", members={owner: "owner", leaving: "expert", taking_over: "expert"})
    served = seed.case(org, leaving, status="served")
    set_default(admin, taking_over, True)
    async with api_db.request(scope_for(owner)) as conn:
        made = await create_replacement_case(
            conn, served, named_expert_id=taking_over, instructing_party_consented=True
        )
    assert row(admin, made.case_id) == (True, taking_over)
    assert row(admin, served) == (False, leaving)


async def test_a_case_the_migration_has_not_reached_yet_stays_as_it_was(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    """The code can go live a moment before migration 0092: a case then with no row must not be switched off."""
    seed.flag("focus_filter", "person", world["expert"])
    admin.execute("delete from app.focus_case_choices where case_id = %s", (world["case"],))
    set_default(admin, world["expert"], True)
    async with api_db.request(scope_for(world["expert"])) as conn:
        state = await focus.case_focus(conn, world["case"])
    assert (state.case_choice, state.account_default, state.on) == (None, True, True)


def test_the_migration_keeps_every_existing_case_as_it_was(admin: psycopg.Connection, seed: Seed) -> None:
    """A case with no row of its own takes what it resolved to: its named expert's account default on that day. A case
    whose own switch was pressed keeps it, and a deleted case gets no row back."""
    on, off = seed.person(), seed.person()
    org = seed.org(members={on: "expert", off: "expert"})
    follows_on, follows_off, pressed_off, gone = (
        seed.case(org, on),
        seed.case(org, off, status="served"),
        seed.case(org, on),
        seed.case(org, on, status="deleted"),
    )
    for case in (follows_on, follows_off, pressed_off, gone):
        admin.execute("delete from app.focus_case_choices where case_id = %s", (case,))
    set_default(admin, on, True)
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, false, %s)", (pressed_off, on)
    )
    (script,) = MIGRATIONS.glob("0092_foundation_*.sql")
    for _ in range(2):  # safe to run again
        admin.execute(script.read_text())
        set_default(admin, on, False)
    assert [row(admin, c) for c in (follows_on, follows_off, pressed_off, gone)] == [
        (True, on),
        (False, off),
        (False, on),
        None,
    ]


async def test_the_flag_counts_for_the_named_expert_whoever_asks(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    """A case member sees the case as it is for the expert: the organisation's flag, the case's row, the default."""
    seed.flag("focus_filter", "organisation", world["org"])
    set_default(admin, world["expert"], True)
    admin.execute("update app.focus_case_choices set enabled = true where case_id = %s", (world["case"],))
    for who in ("expert", "assistant", "viewer"):
        async with api_db.request(scope_for(world[who])) as conn:
            state = await focus.case_focus(conn, world["case"])
            assert (state.flag_on, state.account_default, state.on) == (True, True, True), who


async def test_someone_who_cannot_see_the_case_gets_off(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    set_default(admin, world["expert"], True)
    async with api_db.request(scope_for(world["outsider"])) as conn:
        state = await focus.case_focus(conn, world["case"])
        assert (state.flag_on, state.case_choice, state.account_default, state.on) == (False, None, False, False)
        assert await focus.on_for_case(conn, world["case"]) is False


async def test_only_the_named_expert_records_the_case_choice(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    for who in ("assistant", "viewer", "outsider"):
        async with api_db.request(scope_for(world[who])) as conn:
            assert await focus.set_case_choice(conn, world["case"], True) is None, who
    assert row(admin, world["case"]) == (False, world["expert"])  # as the case was made
    async with api_db.request(scope_for(world["expert"])) as conn:
        done = await focus.set_case_choice(conn, world["case"], True)
    assert done is not None and done.case_choice is True and done.set_by == world["expert"]
    assert done.set_at is not None


async def test_a_second_choice_changes_the_one_row_and_keeps_who_and_when(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await focus.set_case_choice(conn, world["case"], True)
        first = (await focus.case_focus(conn, world["case"])).set_at
        again = await focus.set_case_choice(conn, world["case"], False)
    assert again is not None and again.case_choice is False and again.set_at is not None and first is not None
    assert again.set_at >= first
    rows = admin.execute(
        "select enabled, set_by from app.focus_case_choices where case_id = %s", (world["case"],)
    ).fetchall()
    assert rows == [(False, world["expert"])]


async def test_a_choice_cannot_be_recorded_in_someone_elses_name_or_deleted(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    admin.execute("delete from app.focus_case_choices where case_id = %s", (world["case"],))
    async with api_db.request(scope_for(world["expert"])) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with conn.transaction():
                await conn.execute(
                    "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)",
                    (world["case"], world["assistant"]),
                )
    async with api_db.request(scope_for(world["expert"])) as conn:
        await focus.set_case_choice(conn, world["case"], True)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with conn.transaction():
                await conn.execute("delete from app.focus_case_choices where case_id = %s", (world["case"],))


async def test_a_person_changes_only_their_own_account_default(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await conn.execute("update app.people set focus_review_default = true where id = app.current_person_id()")
        cur = await conn.execute("update app.people set focus_review_default = true where id = %s", (world["viewer"],))
        assert cur.rowcount == 0
    assert admin.execute(
        "select id = %s, focus_review_default from app.people where id in (%s, %s) order by 1 desc",
        (world["expert"], world["expert"], world["viewer"]),
    ).fetchall() == [(True, True), (False, False)]


async def test_a_job_resolves_the_same_answer_for_its_case_and_nothing_for_another(
    worker_dsn: str, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    set_default(admin, world["expert"], True)
    other_expert = seed.person()
    set_default(admin, other_expert, True)
    other = seed.case(seed.org(kind="team", members={other_expert: "owner"}), other_expert)
    seed.flag("focus_filter", "person", other_expert)
    admin.execute("update app.focus_case_choices set enabled = true where case_id = %s", (world["case"],))
    worker = Database(worker_dsn, max_size=1)
    await worker.open()
    try:
        async with worker.job(world["case"]) as conn:
            state = await focus.case_focus(conn, world["case"])
            assert (state.flag_on, state.account_default, state.on) == (True, True, True)
            elsewhere = await focus.case_focus(conn, other)  # not the job's case: nothing is seen
            assert (elsewhere.flag_on, elsewhere.case_choice, elsewhere.on) == (False, None, False)
        admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
        async with worker.job(world["case"]) as conn:
            assert await focus.on_for_case(conn, world["case"]) is False  # the case's own choice, read by the job
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                async with conn.transaction():
                    await conn.execute("update app.focus_case_choices set enabled = true")
    finally:
        await worker.close()


async def test_switching_off_deletes_nothing(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    """Decision 0039, Rollback: a confirmed version, its scores and spot check stay when the case is switched off, and
    switching on again picks up the same version."""
    seed.flag("focus_filter", "person", world["expert"])
    admin.execute(
        "insert into app.focus_versions (case_id, version, confirmed_by, snapshot) values (%s, 1, %s, '{}'::jsonb)",
        (world["case"], world["expert"]),
    )
    async with api_db.request(scope_for(world["expert"])) as conn:
        await focus.set_case_choice(conn, world["case"], True)
        before = await focus.current_focus_version(conn, world["case"])
        await focus.set_case_choice(conn, world["case"], False)
        assert await focus.on_for_case(conn, world["case"]) is False
        assert await focus.current_focus_version(conn, world["case"]) == before
        await focus.set_case_choice(conn, world["case"], True)
        assert await focus.on_for_case(conn, world["case"]) is True
        assert await focus.current_focus_version(conn, world["case"]) == before
