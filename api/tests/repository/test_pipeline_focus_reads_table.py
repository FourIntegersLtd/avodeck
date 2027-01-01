"""Slice A: `focus_ai_reads` (migration 0156, decision 0048): what the AI read answered for one entry in one version.

Ids and closed keys only, never text. An entry the AI did not answer for says `not_read` and holds no grade, so it can
never be taken for one with no link. The worker writes inside a job on that case; people read with the case's view
access and never write. It is a case table in the purge order.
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

COLUMNS = (
    "entry_id", "case_id", "focus_version_id", "status", "grade", "reason_key", "word_ids", "model_id",
    "prompt_version", "batch_id", "job_id",
)  # fmt: skip
READ = (
    f"insert into app.focus_ai_reads ({', '.join(COLUMNS)}) values (%(entry)s, %(case)s, %(version)s, %(status)s,"
    " %(grade)s, %(reason_key)s, %(word_ids)s, %(model_id)s, %(prompt_version)s, %(batch_id)s, %(job_id)s)"
)


def read(w: dict[str, uuid.UUID], **extra: Any) -> dict[str, Any]:
    return {
        **w,
        "status": "read",
        "grade": "clear",
        "reason_key": "zz_ai",
        "word_ids": ["w1"],
        "model_id": "zz",
        "prompt_version": "1",
        "batch_id": uuid.uuid4(),
        "job_id": uuid.uuid4(),
        **extra,
    }


NONE: dict[str, Any] = {"grade": "none", "reason_key": None, "word_ids": []}
NOT_READ: dict[str, Any] = {**NONE, "status": "not_read", "grade": None, "model_id": None}


def count(conn: psycopg.Connection, case: uuid.UUID) -> int:
    row = conn.execute("select count(*) from app.focus_ai_reads where case_id = %s", (case,)).fetchone()
    assert row is not None
    return int(row[0])


def test_the_table_holds_ids_and_closed_keys_and_no_text(admin: psycopg.Connection) -> None:
    found = admin.execute(
        "select column_name from information_schema.columns where table_schema = 'app'"
        " and table_name = 'focus_ai_reads'"
    ).fetchall()
    later = {"times_asked", "page_id", "text_version_id", "not_eligible_reason"}  # 0159 and 0182; the last a closed key
    later |= {"issue_results", "assessed_word_ids"}  # 0185: ids and closed keys only
    assert {r[0] for r in found} == {"id", *COLUMNS, *later, "created_at", "updated_at"}


@pytest.mark.parametrize("extra", [{}, {"grade": "may"}, NONE, NOT_READ], ids=["clear", "may", "none", "not-read"])
def test_an_answer_and_a_missing_answer_are_stored(
    admin: psycopg.Connection, seed: Seed, extra: dict[str, Any]
) -> None:
    w = world(admin, seed)
    admin.execute(READ, read(w, **extra))
    assert count(admin, w["case"]) == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"status": "zz"},
        {"grade": "zz"},
        {"grade": None},
        {"model_id": None},
        {"reason_key": None},
        {"word_ids": []},
        {"reason_key": "A sentence, not a key."},
        {**NONE, "reason_key": "zz_ai"},
        {**NONE, "word_ids": ["w1"]},
        {**NOT_READ, "grade": "none"},
    ],
    ids=["status", "grade", "no-grade", "no-model", "no-reason", "no-words", "prose", "none-reason", "none-words",
         "not-read-graded"],
)  # fmt: skip
def test_a_row_that_does_not_say_what_it_rests_on_is_refused(
    admin: psycopg.Connection, seed: Seed, extra: dict[str, Any]
) -> None:
    w = world(admin, seed)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(READ, read(w, **extra))


def test_an_entry_being_asked_about_holds_no_grade(admin: psycopg.Connection, seed: Seed) -> None:
    """Migration 0164: the job says so before it calls the model."""
    w = world(admin, seed)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(READ, read(w, **NOT_READ | {"status": "asking", "grade": "none"}))
    admin.execute(READ, read(w, **NOT_READ | {"status": "asking"}))
    assert count(admin, w["case"]) == 1


def test_an_entry_has_one_row_per_version_and_belongs_to_the_case(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    admin.execute(READ, read(w))
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(READ, read(w, **NONE))
    other = seed.case(seed.org(members={w["expert"]: "owner"}), w["expert"], packs=LAUNCH.case_row())
    version = add_focus_version(admin, other, 1, w["expert"])
    for wrong in ({**w, "version": version}, {**w, "case": other, "version": version}):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(READ, read(wrong))


def test_an_entry_whose_words_changed_keeps_no_answer(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    admin.execute(READ, read(w))
    admin.execute("update app.record_entries set kind = kind where id = %s", (w["entry"],))
    assert count(admin, w["case"]) == 1
    admin.execute("update app.record_entries set last_n = last_n + 1 where id = %s", (w["entry"],))
    assert count(admin, w["case"]) == 0


def test_people_with_access_read_and_nobody_writes_as_a_person(
    api_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    admin.execute(READ, read(w))
    for person, seen in ((w["expert"], 1), (w["stranger"], 0)):
        with psycopg.connect(api_dsn, autocommit=True) as conn:
            conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
            assert count(conn, w["case"]) == seen
            for statement in (
                READ,
                "update app.focus_ai_reads set grade = 'none' where case_id = %(case)s",
                "delete from app.focus_ai_reads where case_id = %(case)s",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement, read(w))


def test_the_worker_writes_only_inside_a_job_on_the_same_case(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        for job_case in (None, uuid.uuid4()):
            if job_case is not None:
                conn.execute("select set_config('app.job_case_id', %s, false)", (str(job_case),))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(READ, read(w))
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute(READ, read(w))
    assert count(admin, w["case"]) == 1


def test_deleting_the_case_leaves_none_and_another_case_keeps_its_own(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    assert "focus_ai_reads" in CASE_TABLES
    assert PURGE_ORDER.index("focus_ai_reads") < PURGE_ORDER.index("focus_versions")
    w, kept = world(admin, seed), world(admin, seed)
    for each in (w, kept):
        admin.execute(READ, read(each))
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, w["case"]))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (w["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        row = conn.execute("select app.purge_case(%s)", (w["case"],)).fetchone()
    assert row is not None
    assert (count(admin, w["case"]), count(admin, kept["case"])) == (0, 1)
