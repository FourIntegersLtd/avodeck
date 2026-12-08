"""The expert's own choice of focused review (decision 0039, amended): beneath the staff flag `focus_filter`.

Focused review is on for a case only when the flag is on for the case's named expert AND the choice resolves to on:
the case's own choice if one was made, else the named expert's account default, else off. One read contract
(`app.core.contracts.focus`) answers it for routes and jobs alike. The named expert records the case's choice (the
action `question.confirm`) and anyone who can see the case's content reads it; the account default is the person's
own. Switching off keeps everything: nothing here deletes a row.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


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


async def test_it_resolves_the_case_choice_then_the_account_default_then_off(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.on_for_case(conn, world["case"]) is False  # nothing chosen, default off
    set_default(admin, world["expert"], True)
    async with api_db.request(scope_for(world["expert"])) as conn:
        state = await focus.case_focus(conn, world["case"])
        assert (state.flag_on, state.case_choice, state.account_default, state.on) == (True, None, True, True)
        await focus.set_case_choice(conn, world["case"], False)  # the case's own choice beats the default
        assert await focus.on_for_case(conn, world["case"]) is False
    set_default(admin, world["expert"], False)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.on_for_case(conn, world["case"]) is False
        await focus.set_case_choice(conn, world["case"], True)  # and the other way round
        assert await focus.on_for_case(conn, world["case"]) is True


async def test_the_flag_counts_for_the_named_expert_whoever_asks(
    api_db: Database, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    """A case member sees the case as it is for the expert: the organisation's flag and the expert's default."""
    seed.flag("focus_filter", "organisation", world["org"])
    set_default(admin, world["expert"], True)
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
    assert admin.execute(
        "select count(*) from app.focus_case_choices where case_id = %s", (world["case"],)
    ).fetchone() == (0,)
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
    other = seed.case(seed.org(kind="team", members={other_expert: "owner"}), other_expert)
    seed.flag("focus_filter", "person", other_expert)
    set_default(admin, other_expert, True)
    worker = Database(worker_dsn, max_size=1)
    await worker.open()
    try:
        async with worker.job(world["case"]) as conn:
            state = await focus.case_focus(conn, world["case"])
            assert (state.flag_on, state.account_default, state.on) == (True, True, True)
            elsewhere = await focus.case_focus(conn, other)  # not the job's case: nothing is seen
            assert (elsewhere.flag_on, elsewhere.account_default, elsewhere.on) == (False, False, False)
        admin.execute(
            "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, false, %s)",
            (world["case"], world["expert"]),
        )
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
