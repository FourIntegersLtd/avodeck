"""Screen 06: the expert's switch for focused review on a case (decision 0039, amended).

Focused review is on for a case only while the staff flag `focus_filter` is on for the named expert AND the choice
resolves on: the case's own choice, else the expert's account default, else off. `PUT /focus-choice` records the
case's choice (`question.confirm`: the named expert only; anyone else on the case 403, anyone else 404, rule 9; no
step-up). With the choice off the setup routes answer 404 and the reading job makes no issues call and does not
count the issues step as finished, so a letter read while it was off still gives its issues once it is switched on,
without asking the questions again. Switching off deletes nothing. No letter text reaches a log (rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import RecordedBedrock
from app.core.db import Database
from tests.http.test_setup_focus_confirm import confirm, give_period
from tests.http.test_setup_focus_issues import ISSUES, issue_rows
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    PARTY,
    PARTY_ROLE,
    add_letter,
    app,
    crypto,
    model,
    run_job,
    storage,
    url,
    worker_db,
    world,
)
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


@pytest.fixture
def flag_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


def choice(world: dict[str, uuid.UUID]) -> str:
    return url(world, "focus-choice")


def jobs(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select id, status from app.jobs where case_id = %s and kind = 'extract_questions' order by created_at",
        (world["case"],),
    ).fetchall()


def chosen(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[tuple[Any, ...]]:
    """The case's row, and whether anyone has changed it since the case was made."""
    return admin.execute(
        "select enabled, set_at <> created_at from app.focus_case_choices where case_id = %s", (world["case"],)
    ).fetchall()


def finish_jobs(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    """The worker finished the reading job (the tests run its handler directly, so the row is still queued)."""
    for status in ("running", "done"):
        admin.execute(
            "update app.jobs set status = %s where case_id = %s and kind = 'extract_questions'", (status, world["case"])
        )


async def read_with_choice_off(
    client: Any, world: dict[str, uuid.UUID], worker_db: Database, admin: psycopg.Connection
) -> None:
    """The letter is read while focused review is off for the case: the questions only."""
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    finish_jobs(admin, world)


# --- the route -----------------------------------------------------------------------------------------------


async def test_signed_out_is_401(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(None)
    assert (await client.put(choice(world), json={"enabled": True})).status_code == 401


async def test_only_the_named_expert_sets_the_choice_and_everyone_else_off_the_case_is_told_404(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    for person in ("assistant", "viewer"):
        refused = await (await client_for(world[person])).put(choice(world), json={"enabled": True})
        assert refused.status_code == 403, person
    assert (await (await client_for(world["outsider"])).put(choice(world), json={"enabled": True})).status_code == 404
    assert chosen(admin, world) == [(True, False)]  # as the case was made


async def test_the_choice_cannot_be_made_while_the_staff_flag_is_off(
    client_for: ClientFor, world: dict[str, uuid.UUID], admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    assert (await client.put(choice(world), json={"enabled": True})).status_code == 404
    assert chosen(admin, world) == [(True, False)]  # as the case was made


async def test_the_expert_records_the_choice_without_step_up_and_it_needs_csrf(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"], aal="aal1")  # not stepped up
    off = await client.put(choice(world), json={"enabled": False})
    assert off.status_code == 200, off.text
    body = off.json()
    assert (body["available"], body["case_choice"], body["account_default"], body["on"]) == (True, False, True, False)
    assert body["set_by"] == str(world["expert"]) and body["set_at"] is not None
    assert (await client.get(choice(world))).json()["on"] is False  # the foundation's GET reads the same
    on = await client.put(choice(world), json={"enabled": True})
    assert on.json()["on"] is True and on.json()["case_choice"] is True
    for bad in ({"enabled": "maybe"}, {}, {"enabled": True, "extra": 1}):
        assert (await client.put(choice(world), json=bad)).status_code == 422, bad
    no_csrf = await client_for(world["expert"], csrf=False)
    assert (await no_csrf.put(choice(world), json={"enabled": False})).status_code == 403
    assert (await client.get(choice(world))).json()["on"] is True
    audit = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'focus.choice_changed'", (world["case"],)
    ).fetchone()
    assert audit == (2,)


async def test_the_account_default_changes_nothing_in_a_case_already_made(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(url(world, "focus"))).status_code == 200  # the default was on when the case was made
    assert (await client.put("/v1/me/focus-default", json={"enabled": False})).status_code == 200
    assert (await client.get(url(world, "focus"))).status_code == 200
    assert (await client.put(choice(world), json={"enabled": False})).json()["on"] is False
    assert (await client.put("/v1/me/focus-default", json={"enabled": True})).status_code == 200
    assert (await client.get(url(world, "focus"))).status_code == 404


# --- setup with the choice off -------------------------------------------------------------------------------


async def test_with_the_choice_off_setup_flows_as_with_the_flag_off(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await read_with_choice_off(client, world, worker_db, admin)
    assert len(model.requests) == 1 and issue_rows(admin, world) == []  # the questions only
    for method, tail in (("get", "focus"), ("post", "focus/issues"), ("post", "focus/confirm")):
        response = await getattr(client, method)(
            url(world, tail), **({"json": {"text": "x"}} if method == "post" else {})
        )
        assert response.status_code == 404, tail
    assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4


# --- the trap: a letter read before focused review was on ----------------------------------------------------


async def test_switching_on_after_the_letter_was_read_finds_its_issues_without_asking_the_questions_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await read_with_choice_off(client, world, worker_db, admin)
    before = len(jobs(admin, world))

    assert (await client.put(choice(world), json={"enabled": True})).json()["on"] is True
    queued = jobs(admin, world)
    assert len(queued) == before + 1 and queued[-1][1] == "queued"
    shown = (await client.get(url(world, "focus"))).json()  # the screen learns over the live channel; here it reads
    assert shown["reading"] is True and shown["issues"] == []

    await run_job(worker_db, world, str(queued[-1][0]))
    got = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in got["issues"]] == ISSUES
    assert got["reading"] is False
    assert len(model.requests) == 2  # the questions once, the issues once: the questions were not asked again
    assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4


async def test_a_letter_read_before_this_change_with_the_old_step_recorded_and_no_issues_still_awaits_them(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    """Before the choice existed the reading job recorded the issues step even with the flag off, though it asked for
    no issues. Every such letter has that step recorded under its old name and no issues; it must still be found."""
    client = await client_for(world["expert"])
    await read_with_choice_off(client, world, worker_db, admin)
    job = jobs(admin, world)[0][0]
    admin.execute(
        "insert into app.job_steps (job_id, case_id, step) values (%s, %s, 'save_issues_1')", (job, world["case"])
    )  # how the old job left it
    assert issue_rows(admin, world) == []
    before = len(jobs(admin, world))

    assert (await client.put(choice(world), json={"enabled": True})).json()["on"] is True
    queued = jobs(admin, world)
    assert len(queued) == before + 1 and queued[-1][1] == "queued"
    await run_job(worker_db, world, str(queued[-1][0]))
    got = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in got["issues"]] == ISSUES
    assert len(model.requests) == 2  # the questions once, the issues once


def test_the_database_reads_the_issues_step_by_its_new_name(admin: psycopg.Connection) -> None:
    """A database built before migration 0394 (it must be applied with `--include-all` when later numbers exist) still
    reads the old step name, and the trap tests then fail on job counts; this says why."""
    row = admin.execute("select pg_get_functiondef('app.setup_issues_awaited(uuid)'::regprocedure)").fetchone()
    assert row is not None and "save_focus_issues_" in row[0] and "'save_issues_'" not in row[0]


async def test_switching_on_twice_before_the_worker_starts_queues_one_job(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await read_with_choice_off(client, world, worker_db, admin)
    before = len(jobs(admin, world))
    await client.put(choice(world), json={"enabled": True})
    await client.put(choice(world), json={"enabled": False})
    await client.put(choice(world), json={"enabled": True})
    assert len(jobs(admin, world)) == before + 1


async def test_switching_on_with_nothing_left_to_ask_queues_nothing(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    assert (await client.put(choice(world), json={"enabled": True})).status_code == 200  # no letter yet
    assert jobs(admin, world) == []


async def test_switching_off_deletes_nothing_and_switching_on_again_shows_it_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])  # the default is on: questions and issues
    finish_jobs(admin, world)
    first = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in first["issues"]] == ISSUES
    give_period(admin, world)
    await confirm(client, world)
    kept = {
        t: admin.execute(f"select count(*) from app.{t} where case_id = %s", (world["case"],)).fetchone()  # noqa: S608
        for t in ("focus_issues", "focus_terms", "focus_versions")
    }

    assert (await client.put(choice(world), json={"enabled": False})).json()["on"] is False
    assert (await client.get(url(world, "focus"))).status_code == 404
    assert issue_rows(admin, world)  # still there
    assert len(jobs(admin, world)) == 1  # switching off queues nothing

    assert (await client.put(choice(world), json={"enabled": True})).json()["on"] is True
    again = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in again["issues"]] == ISSUES
    assert again["version"] == 1
    assert len(jobs(admin, world)) == 1  # nothing was waiting, so nothing was queued
    assert len(model.requests) == 2
    for table, count in kept.items():
        now = admin.execute(f"select count(*) from app.{table} where case_id = %s", (world["case"],)).fetchone()  # noqa: S608
        assert now == count, table
