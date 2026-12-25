"""Migration 0241: the facts the old Undo left checked (BLOCKS-001, PR 421) are put back to what they were.

Until 0240, undoing "Not right" sent "correct", so a fact nobody had accepted became checked and could be cited. The
repair plays each fact's check log again, reading such a "correct" as the undo it was meant to be. A fact the expert
has decided on since is theirs and stays. Values are made up.
"""

# ruff: noqa: F811 (the fixture of the guard tests is imported and then named as an argument)

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.features.reader import repo
from app.features.reader.repo import before_rejection
from tests.security.test_reader_provenance_integrity import _fact, db_world  # noqa: F401
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
QUIET = "quarantine_undone"


def repair(admin: psycopg.Connection) -> None:
    (script,) = tuple(MIGRATIONS.glob("0241_reader_*.sql"))
    admin.execute(script.read_text())


def history(admin: psycopg.Connection, w: dict[str, Any], status: str, actions: list[str]) -> uuid.UUID:
    """A fact now in `status` whose log holds `actions`; "name:reason" gives the row a reason."""
    fact_id = _fact(admin, w, status)
    for entry in actions:
        action, _, reason = entry.partition(":")
        admin.execute(
            "insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value, new_value, reason)"
            " values (%s, %s, %s, %s, 'val', 'val', %s)",
            (w["case"], fact_id, w["expert"], action, reason or None),
        )
    return fact_id


def now(admin: psycopg.Connection, fact_id: uuid.UUID) -> str:
    row = admin.execute("select status from app.facts where id = %s", (fact_id,)).fetchone()
    assert row is not None
    return str(row[0])


def rows(admin: psycopg.Connection, fact_id: uuid.UUID) -> list[str]:
    found = admin.execute("select action from app.fact_verifications where fact_id = %s order by seq", (fact_id,))
    return [r[0] for r in found.fetchall()]


def audited(admin: psycopg.Connection, fact_id: uuid.UUID) -> int:
    row = admin.execute(
        "select count(*) from app.audit_log where action = 'fact.check_repaired' and target = %s", (f"fact:{fact_id}",)
    ).fetchone()
    assert row is not None
    return int(row[0])


# name -> (status now, log, status after the repair)
HISTORIES: dict[str, tuple[str, list[str], str]] = {
    "never checked": ("verified", ["not_right", "correct"], "suggested"),
    "changed, not checked again": ("verified", ["edit", "not_right", "correct"], "edited"),
    "had been checked": ("verified", ["correct", "not_right", "correct"], "verified"),
    "moved since": ("verified", ["not_right", "correct", "move"], "suggested"),
    "twice over": ("verified", ["not_right", "correct", "not_right", "correct"], "suggested"),
    "set aside and put back since": (
        "verified",
        ["not_right", "correct", "not_right:page_set_aside", f"correct:{QUIET}"],
        "suggested",
    ),
    "changed by the expert since": ("edited", ["not_right", "correct", "edit"], "edited"),
    "confirmed by the expert since": ("verified", ["not_right", "correct", "correct"], "verified"),
    "undone and checked since": ("verified", ["not_right", "correct", "undo", "correct"], "verified"),
    "checked after a proper undo": ("verified", ["not_right", "undo", "correct"], "verified"),
    "set aside and put back": (
        "verified",
        ["correct", "not_right:page_set_aside", f"correct:{QUIET}"],
        "verified",
    ),
}


@pytest.mark.parametrize("name", sorted(HISTORIES))
async def test_only_a_check_nobody_made_is_taken_back(
    admin: psycopg.Connection, db_world: dict[str, Any], name: str
) -> None:
    status, actions, after = HISTORIES[name]
    fact_id = history(admin, db_world, status, actions)
    repair(admin)
    assert now(admin, fact_id) == after
    changed = after != status
    assert len(rows(admin, fact_id)) == len(actions) + changed, "a change leaves a row in the check log"
    assert audited(admin, fact_id) == changed
    repair(admin)
    assert now(admin, fact_id) == after
    assert len(rows(admin, fact_id)) == len(actions) + changed, "safe to run twice"
    assert audited(admin, fact_id) == changed


@pytest.mark.parametrize(("accepted", "before"), [([], "suggested"), (["edit"], "edited")])
async def test_a_fact_marked_not_right_again_since_no_longer_comes_back_checked(
    admin: psycopg.Connection, db_world: dict[str, Any], accepted: list[str], before: str
) -> None:
    fact_id = history(admin, db_world, "rejected", [*accepted, "not_right", "correct", "not_right"])
    repair(admin)
    assert now(admin, fact_id) == "rejected"
    said = admin.execute("select app.fact_status_before_rejection(%s)", (fact_id,)).fetchone()
    assert said == (before,), "what Undo would give back"
    held = rows(admin, fact_id)
    repair(admin)
    assert rows(admin, fact_id) == held


async def test_a_page_set_aside_since_does_not_put_the_check_back(
    admin: psycopg.Connection, db_world: dict[str, Any]
) -> None:
    fact_id = history(admin, db_world, "rejected", ["not_right", "correct", "not_right:page_set_aside"])
    admin.execute(
        "insert into app.page_quarantines (case_id, bundle_id, page_id, status, reason, prior_facts)"
        " select %s, p.bundle_id, p.id, 'confirmed', 'other_name',"
        " jsonb_build_array(jsonb_build_object('id', %s::uuid, 'status', 'verified')) from app.pages p where p.id = %s",
        (db_world["case"], fact_id, db_world["page"]),
    )
    repair(admin)
    kept = admin.execute(
        "select prior_facts from app.page_quarantines where page_id = %s", (db_world["page"],)
    ).fetchone()
    assert kept == ([{"id": str(fact_id), "status": "suggested"}],)


async def test_a_fact_the_system_withdrew_is_left_alone(admin: psycopg.Connection, db_world: dict[str, Any]) -> None:
    fact_id = history(admin, db_world, "rejected", ["not_right", "correct", "not_right"])
    admin.execute("update app.facts set withdrawn_reason = 'reread' where id = %s", (fact_id,))
    repair(admin)
    assert rows(admin, fact_id) == ["not_right", "correct", "not_right"]


async def test_a_fact_put_back_to_not_checked_loses_its_please_check_flag(
    admin: psycopg.Connection, db_world: dict[str, Any]
) -> None:
    """As Undo and a new named expert leave it: the flag is about a check, and there is none any more."""
    fact_id = history(admin, db_world, "verified", ["not_right", "correct"])
    admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'recheck', %s)",
        (db_world["case"], fact_id, db_world["expert"]),
    )
    repair(admin)
    held = admin.execute("select count(*) from app.fact_flags where fact_id = %s", (fact_id,)).fetchone()
    assert held == (0,)


async def test_the_repair_holds_every_fact_before_it_writes_the_audit_trail(
    admin: psycopg.Connection, admin_dsn: str, db_world: dict[str, Any]
) -> None:
    """Taking them one at a time, it would hold the audit trail while it waits for a fact whose holder is waiting
    for the audit trail."""
    held = sorted(history(admin, db_world, "verified", ["not_right", "correct"]) for _ in range(2))[1]
    with ThreadPoolExecutor(1) as pool, psycopg.connect(admin_dsn) as holder:
        holder.execute("select 1 from app.facts where id = %s for update", (held,))
        with psycopg.connect(admin_dsn, autocommit=True) as repairer:
            running = pool.submit(repair, repairer)
            time.sleep(1)
            waited = not running.done()
            free = holder.execute("select pg_try_advisory_xact_lock(7410001)").fetchone()
            holder.commit()
            running.result(timeout=30)
    assert waited and free == (True,)


async def test_the_repair_writes_every_case_log_before_the_audit_trail(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str, db_world: dict[str, Any]
) -> None:
    """The app takes a case's check log, then the audit trail. A repair that wrote one case's audit row and then
    took the next case's log would take them the other way round, against a click in flight on that case."""
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    other = {"case": case, "expert": expert, "page": seed.page(case, seed.document(case), 1)}
    made = [(history(admin, w, "verified", ["not_right", "correct"]), w) for w in (db_world, other)]
    last = max(made, key=lambda m: m[0])[1]["case"]  # the repair goes by fact id
    with ThreadPoolExecutor(1) as pool, psycopg.connect(admin_dsn) as holder:
        holder.execute("select pg_advisory_xact_lock(7410203, hashtext(%s))", (str(last),))  # a click on that case
        with psycopg.connect(admin_dsn, autocommit=True) as repairer:
            running = pool.submit(repair, repairer)
            time.sleep(1)
            waited = not running.done()
            free = holder.execute("select pg_try_advisory_xact_lock(7410001)").fetchone()
            holder.commit()
            running.result(timeout=30)
    assert waited and free == (True,)


async def test_a_page_read_again_before_the_repair_still_asks_for_a_check_on_undo(
    admin: psycopg.Connection, admin_dsn: str, db_world: dict[str, Any]
) -> None:
    """The rows the repair adds to a rejected fact must not move the time "Not right" was pressed."""
    fact_id = history(admin, db_world, "rejected", ["edit", "not_right", "correct", "not_right"])
    admin.execute("update app.ocr_words set created_at = clock_timestamp() where page_id = %s", (db_world["page"],))
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        assert (await before_rejection(conn, fact_id)).read_again, "control"
        repair(admin)
        after = await before_rejection(conn, fact_id)
    assert (after.status, after.please_check, after.read_again) == ("edited", True, True)


@pytest.mark.parametrize("accepted", [[], ["edit"]])
async def test_the_time_shown_for_a_fact_marked_not_right_stays_the_experts_own(
    admin: psycopg.Connection, admin_dsn: str, db_world: dict[str, Any], accepted: list[str]
) -> None:
    """The repair's rows are not a decision of anybody's, so they are never shown as the latest one."""
    fact_id = history(admin, db_world, "rejected", [*accepted, "not_right", "correct", "not_right"])
    pressed = admin.execute("select max(at) from app.fact_verifications where fact_id = %s", (fact_id,)).fetchone()
    time.sleep(0.05)
    repair(admin)
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        shown = await repo.fact(conn, db_world["case"], fact_id)
    assert shown is not None and pressed is not None
    assert shown["verified_at"] == pressed[0]
