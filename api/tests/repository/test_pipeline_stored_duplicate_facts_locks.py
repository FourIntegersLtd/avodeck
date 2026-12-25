"""Slice A: migration 0162 beside people who are working (FR-22). It looks for references twice: a fact somebody named
after the long look, in a place the database does not link to the facts, stays. Values are made up."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from tests.repository.test_pipeline_stored_duplicate_facts import (
    World,
    _cited_in_an_opinion,
    _commented,
    _in_the_record_of_who_did_what,
    scripts,
    world,  # noqa: F401  (fixture)
)


def _found_by_a_check(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.findings (case_id, check_key, rule, evidence_fact_ids, pack_version)"
        " values (%s, 'zz_check', 'zz_rule', %s, 'zz')",
        (w.case, [fact]),
    )


@pytest.fixture
def other(admin_dsn: str) -> Iterator[psycopg.Connection]:
    """A second connection, which never waits for ever."""
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute("set statement_timeout = '20s'")
        yield conn


@pytest.mark.parametrize(
    "refer",
    [_found_by_a_check, _cited_in_an_opinion, _commented, _in_the_record_of_who_did_what],
    ids=lambda f: f.__name__.strip("_"),
)
def test_a_fact_named_after_the_long_look_stays(
    world: World,  # noqa: F811
    other: psycopg.Connection,
    refer: Callable[[World, uuid.UUID], None],
) -> None:
    world.fact()
    used, spare = world.fact(), world.fact()
    reason, repair = scripts()
    world.admin.execute(reason.read_text())
    with ThreadPoolExecutor(1) as pool:
        with world.admin.transaction():
            # The look and its row locks can go on beside this lock; the change to the facts has to wait for it.
            world.admin.execute("lock table app.facts in share mode")
            running = pool.submit(other.execute, repair.read_text())
            waits_for_the_facts(world.admin, other.info.backend_pid)
            refer(world, used)
        running.result(timeout=30)
    assert world.withdrawn() == {spare}, "the one named meanwhile stays"


def waits_for_the_facts(admin: psycopg.Connection, pid: int) -> None:
    deadline = time.monotonic() + 15
    while True:
        waiting = admin.execute(
            "select mode from pg_locks where pid = %s and relation = 'app.facts'::regclass and not granted", (pid,)
        ).fetchall()
        if waiting:
            assert waiting == [("RowExclusiveLock",)], "it waits to change the facts, not to look"
            return
        assert time.monotonic() < deadline, "the migration did not reach its change"
        time.sleep(0.02)
