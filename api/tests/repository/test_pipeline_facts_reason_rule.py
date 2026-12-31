"""Slice A: the rule that allows the reason `duplicate` (FR-22, migrations 0161 and 0163).

0161 locks the whole table of facts, so it gives up soon when it cannot have the lock, and leaves the look at every
stored row to 0163, which locks out neither readers nor writers. Values are made up.
"""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from tests.repository.test_pipeline_stored_duplicate_facts import (
    MIGRATIONS,
    World,
    scripts,
    world,  # noqa: F401  (fixture)
)
from tests.repository.test_pipeline_stored_duplicate_facts_locks import other  # noqa: F401  (fixture)

CHECK = "facts_withdrawn_reason_check"


def validates() -> Path:
    (found,) = MIGRATIONS.glob("0163_pipeline_*.sql")
    return found


def is_validated(admin: psycopg.Connection) -> bool:
    row = admin.execute(
        "select convalidated from pg_constraint where conrelid = 'app.facts'::regclass and conname = %s", (CHECK,)
    ).fetchone()
    assert row is not None
    return bool(row[0])


def rule(admin: psycopg.Connection) -> str:
    row = admin.execute(
        "select pg_get_constraintdef(oid) from pg_constraint where conrelid = 'app.facts'::regclass and conname = %s",
        (CHECK,),
    ).fetchone()
    assert row is not None
    return str(row[0])


def test_the_new_rule_gives_up_soon_when_somebody_uses_the_facts(
    world: World,  # noqa: F811
    other: psycopg.Connection,  # noqa: F811
) -> None:
    """A change that waits for the whole table holds up everyone who comes after it."""
    reason, _ = scripts()
    with world.admin.transaction():
        world.admin.execute("select 1 from app.facts limit 1")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.execute(reason.read_text())
    assert other.execute("show lock_timeout").fetchone() == ("0",)
    other.execute(reason.read_text())
    assert other.execute("show lock_timeout").fetchone() == ("0",), "later migrations keep their own setting"


def test_the_stored_rows_are_checked_apart_from_the_new_rule(world: World) -> None:  # noqa: F811
    world.fact()
    spare = world.fact()
    world.migrate()
    assert not is_validated(world.admin), "0161 looks at no stored row while it locks everyone out"
    assert world.withdrawn() == {spare}
    with world.admin.transaction():
        world.admin.execute(validates().read_text())
        held = world.admin.execute(
            "select mode from pg_locks where relation = 'app.facts'::regclass and pid = pg_backend_pid()"
        ).fetchall()
    assert is_validated(world.admin)
    assert not {m for (m,) in held} & {"ShareLock", "ShareRowExclusiveLock", "ExclusiveLock", "AccessExclusiveLock"}


def test_down_and_up_again_leave_the_same_rule(world: World) -> None:  # noqa: F811
    world.fact()
    spare = world.fact()
    ups = [*scripts(), validates()]
    for script in ups:
        world.admin.execute(script.read_text())
    before = rule(world.admin)
    for script in reversed(ups):
        world.admin.execute((MIGRATIONS / "down" / script.name).read_text())
    assert "duplicate" not in rule(world.admin)
    assert world.rows()[spare][:2] == ("rejected", "replaced")
    for script in ups:
        world.admin.execute(script.read_text())
    assert rule(world.admin) == before and is_validated(world.admin)
