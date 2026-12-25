"""Slice A: `entry_focus_raises`, `focus_route_runs` and the core columns (migration 0154, decision 0048).

- Ids and closed keys only, never text. The rules of the contract types (`EntryRaise`, `RouteRun`, `CoreEntry`) are
  repeated by the tables.
- An entry and a version must belong to the case the row names. The worker writes inside a job on that case; people
  read with the case's view access and never write.
- Both are case tables in the purge order, and deleting a case leaves none.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from tests.repository.test_pipeline_focus_scores_table import world
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

RAISE = (
    "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, reason_key, mention, term_id,"
    " word_ids, model_id, prompt_version) values (%(entry)s, %(case)s, %(version)s, %(route)s, %(reason_key)s,"
    " %(mention)s, %(term_id)s, %(word_ids)s, %(model_id)s, %(prompt_version)s)"
)
RUN = (
    "insert into app.focus_route_runs (case_id, focus_version_id, route, status, considered, raised, not_covered,"
    " pack_versions, rule_set, started_at, finished_at) values (%(case)s, %(version)s, %(route)s, %(status)s,"
    " %(considered)s, %(raised)s, %(not_covered)s, '{}', 2, now(), now() + %(took)s * interval '1 second')"
)
TERM = uuid.uuid4()
TABLES = ("entry_focus_raises", "focus_route_runs")


def raised(w: dict[str, uuid.UUID], **extra: Any) -> dict[str, Any]:
    empty = dict.fromkeys(("reason_key", "mention", "term_id", "model_id", "prompt_version"))
    return {**w, **empty, "route": "words", "term_id": TERM, "word_ids": ["w1"], **extra}


def route_run(w: dict[str, uuid.UUID], **extra: Any) -> dict[str, Any]:
    return {**w, "route": "words", "status": "ran", "considered": 2, "raised": 1, "not_covered": 0, "took": 1, **extra}


def count(conn: psycopg.Connection, table: str, case: uuid.UUID) -> int:
    row = conn.execute(f"select count(*) from app.{table} where case_id = %s", (case,)).fetchone()
    assert row is not None
    return int(row[0])


def test_the_tables_hold_ids_keys_and_numbers_and_no_text(admin: psycopg.Connection) -> None:
    def columns(table: str) -> set[str]:
        return {
            r[0]
            for r in admin.execute(
                "select column_name from information_schema.columns where table_schema = 'app' and table_name = %s",
                (table,),
            ).fetchall()
        }

    shared = {"id", "case_id", "focus_version_id", "route", "created_at"}
    assert columns("entry_focus_raises") == shared | {
        "entry_id",
        "reason_key",
        "mention",
        "term_id",
        "word_ids",
        "model_id",
        "prompt_version",
    }
    assert columns("focus_route_runs") == shared | {
        "status",
        "considered",
        "raised",
        "not_covered",
        "missed_entry_ids",
        "pack_versions",
        "rule_set",
        "started_at",
        "finished_at",
    }


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"mention": "negated"},
        {"mention": "historical"},
        {"mention": "family"},
        {"route": "codes", "term_id": None, "reason_key": "zz_code"},
        {"route": "meaning", "term_id": None, "reason_key": "zz_close", "word_ids": [], "model_id": "zz-model"},
        {"route": "rules", "term_id": None, "reason_key": "zz_rule", "word_ids": []},
        {"route": "ai_read", "term_id": None, "reason_key": "zz_ai", "model_id": "zz", "prompt_version": "1"},
    ],
)
def test_a_raise_the_contract_allows_is_stored(admin: psycopg.Connection, seed: Seed, extra: dict[str, Any]) -> None:
    w = world(admin, seed)
    admin.execute(RAISE, raised(w, **extra))
    assert count(admin, "entry_focus_raises", w["case"]) == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"route": "guess"},
        {"mention": "zz_unsure"},
        {"term_id": None},
        {"word_ids": []},
        {"reason_key": "A sentence, not a key."},
        {"route": "rules", "term_id": None},
        {"route": "codes", "term_id": None, "reason_key": "zz_code", "word_ids": []},
        {"route": "ai_read", "term_id": None, "reason_key": "zz_ai", "model_id": "zz"},
    ],
    ids=["route", "mention", "no-term", "no-words", "prose", "no-reason", "code-no-words", "ai-no-prompt"],
)
def test_a_raise_the_contract_refuses_is_refused(admin: psycopg.Connection, seed: Seed, extra: dict[str, Any]) -> None:
    w = world(admin, seed)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(RAISE, raised(w, **extra))


def test_an_entry_has_one_row_per_route_and_place(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    meaning: dict[str, Any] = {"route": "meaning", "term_id": None, "reason_key": "zz_close", "word_ids": []}
    for extra in ({}, {"word_ids": ["w2"]}, {"term_id": uuid.uuid4()}, meaning):
        admin.execute(RAISE, raised(w, **extra))
    for again in ({}, meaning):
        with pytest.raises(psycopg.errors.UniqueViolation):
            admin.execute(RAISE, raised(w, **again))
    assert count(admin, "entry_focus_raises", w["case"]) == 4


@pytest.mark.parametrize(
    "extra",
    [
        {"route": "guess"},
        {"status": "done"},
        {"not_covered": 1},
        {"status": "off"},
        {"raised": -1},
        {"raised": 3},
        {"took": -1},
    ],
    ids=["route", "status", "ran-left-some-out", "off-looked", "negative", "raised-more-than-seen", "ends-first"],
)
def test_a_run_record_that_does_not_add_up_is_refused(
    admin: psycopg.Connection, seed: Seed, extra: dict[str, Any]
) -> None:
    w = world(admin, seed)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(RUN, route_run(w, **extra))


def test_a_version_has_one_run_record_per_route(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    admin.execute(RUN, route_run(w))
    admin.execute(RUN, route_run(w, route="meaning", status="failed", considered=0, raised=0, not_covered=2))
    admin.execute(RUN, route_run(w, route="codes", status="off", considered=0, raised=0))
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(RUN, route_run(w))


def test_a_core_entry_has_one_of_four_reasons_and_no_other_entry_has_one(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band)"
        " values (%(entry)s, %(case)s, %(version)s, 'none')",
        w,
    )
    set_core = "update app.entry_focus_scores set core = %s, core_reason = %s where entry_id = %s"
    row = admin.execute("select core, core_reason from app.entry_focus_scores where entry_id = %s", (w["entry"],))
    assert row.fetchone() == (False, None)
    for reason in ("period", "undated", "kind", "source"):
        admin.execute(set_core, (True, reason, w["entry"]))
    for core, bad in ((True, None), (False, "kind"), (True, "zz_other")):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(set_core, (core, bad, w["entry"]))


def test_a_row_naming_another_cases_entry_or_version_is_refused(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    other = seed.case(seed.org(members={w["expert"]: "owner"}), w["expert"], packs=LAUNCH.case_row())
    other_version = add_focus_version(admin, other, 1, w["expert"])
    for statement, row in (
        (RAISE, raised({**w, "case": other, "version": other_version})),
        (RAISE, raised({**w, "version": other_version})),
        (RUN, route_run({**w, "version": other_version})),
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(statement, row)


def test_people_with_access_read_and_nobody_writes_as_a_person(
    api_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    admin.execute(RAISE, raised(w))
    admin.execute(RUN, route_run(w))
    for person, seen in ((w["expert"], 1), (w["stranger"], 0)):
        with psycopg.connect(api_dsn, autocommit=True) as conn:
            conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
            assert [count(conn, table, w["case"]) for table in TABLES] == [seen, seen]
            for statement, row in (
                (RAISE, raised(w, word_ids=["w9"])),
                (RUN, route_run(w, route="rules")),
                ("update app.entry_focus_raises set mention = 'family' where case_id = %(case)s", w),
                ("update app.focus_route_runs set status = 'failed' where case_id = %(case)s", w),
                ("delete from app.entry_focus_raises where case_id = %(case)s", w),
                ("delete from app.focus_route_runs where case_id = %(case)s", w),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement, row)


def test_the_worker_writes_only_inside_a_job_on_the_same_case(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        for job_case in (None, uuid.uuid4()):
            if job_case is not None:
                conn.execute("select set_config('app.job_case_id', %s, false)", (str(job_case),))
            for statement, row in ((RAISE, raised(w)), (RUN, route_run(w))):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement, row)
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute(RAISE, raised(w))
        conn.execute(RUN, route_run(w))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # a raise is written or replaced, never changed
            conn.execute("update app.entry_focus_raises set mention = 'family' where case_id = %s", (w["case"],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # the record that a route ran is never removed
            conn.execute("delete from app.focus_route_runs where case_id = %s", (w["case"],))
    assert [count(admin, table, w["case"]) for table in TABLES] == [1, 1]


def test_deleting_the_case_leaves_none_and_another_case_keeps_its_own(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    assert set(TABLES) <= CASE_TABLES and set(TABLES) <= set(PURGE_ORDER)
    w, kept = world(admin, seed), world(admin, seed)
    for each in (w, kept):
        admin.execute(RAISE, raised(each))
        admin.execute(RUN, route_run(each))
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, w["case"]))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (w["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute("select app.purge_case(%s)", (w["case"],))
    assert [count(admin, table, w["case"]) for table in TABLES] == [0, 0]
    assert [count(admin, table, kept["case"]) for table in TABLES] == [1, 1]


def test_an_entry_whose_words_moved_counts_as_missed_by_every_search_that_names_what_it_missed(
    admin: psycopg.Connection, seed: Seed
) -> None:
    """What a search saw in the entry is gone (0157), so its record cannot go on saying that it looked at it."""
    w = world(admin, seed)
    other = uuid.uuid4()
    for route in ("words", "meaning", "codes"):
        admin.execute(RUN, route_run(w, route=route))
    named = "update app.focus_route_runs set missed_entry_ids = %s where focus_version_id = %s and route = %s"
    admin.execute(named, ([other], w["version"], "words"))
    admin.execute(named, ([], w["version"], "meaning"))
    admin.execute("insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
                  " values (%(entry)s, %(case)s, %(version)s, 'none', 0, '[]') on conflict do nothing", w)  # fmt: skip
    admin.execute("update app.record_entries set event_date = '2019-01-01' where id = %s", (w["entry"],))
    missed = "select route, missed_entry_ids, considered from app.focus_route_runs where focus_version_id = %s"
    assert {r[0]: r[1] for r in admin.execute(missed, (w["version"],))} == {
        "words": [other], "meaning": [], "codes": None,
    }, "a date is not a move"  # fmt: skip
    for _ in range(2):
        admin.execute("update app.record_entries set last_n = last_n + 1 where id = %s", (w["entry"],))
        assert {r[0]: (r[1], r[2]) for r in admin.execute(missed, (w["version"],))} == {
            "words": ([other, w["entry"]], 2), "meaning": ([w["entry"]], 2), "codes": (None, 2),
        }, "the numbers wait for the sort"  # fmt: skip
