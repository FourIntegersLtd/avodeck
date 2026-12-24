"""Slice A: `entry_focus_scores` (migration 0148, decision 0039): the pile one entry sits in for one focus version.

- One row per (entry, focus version); the band is one of five; `matched` is a list of ids, never text.
- An entry and a focus version must belong to the case the row names.
- The worker writes inside a job on the same case; people read through the case's view access and cannot write.
- It is a case table in the purge order (before `record_entries`), and deleting a case leaves none.
- The job kind `score_focus` is registered with its action in `app.job_kind_actions`.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed


def world(admin: psycopg.Connection, seed: Seed) -> dict[str, uuid.UUID]:
    expert, stranger = seed.person(), seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page = seed.page(case, seed.document(case), 1)
    return {
        "expert": expert,
        "stranger": stranger,
        "case": case,
        "page": page,
        "entry": add_entry(admin, case, page, 1),
        "version": add_focus_version(admin, case, 1, expert),
    }


def add_score(
    admin: psycopg.Connection, w: dict[str, uuid.UUID], *, band: str = "match", matched: object | None = None
) -> None:
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, %s, 1, %s)",
        (w["entry"], w["case"], w["version"], band, json.dumps([] if matched is None else matched)),
    )


def test_the_table_holds_ids_and_numbers_and_no_text(admin: psycopg.Connection) -> None:
    cols = {
        r[0]: r[1]
        for r in admin.execute(
            "select column_name, data_type from information_schema.columns"
            " where table_schema = 'app' and table_name = 'entry_focus_scores'"
        ).fetchall()
    }
    assert cols == {
        "id": "uuid",
        "entry_id": "uuid",
        "case_id": "uuid",
        "focus_version_id": "uuid",
        "band": "text",
        "score": "real",
        "matched": "jsonb",
        "core": "boolean",
        "core_reason": "text",  # one of four closed keys, checked by the table (test_pipeline_focus_raises_table.py)
        "created_at": "timestamp with time zone",
    }


def test_the_band_is_one_of_five_and_matched_is_a_list(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    for ok in ("match", "possible", "always", "unreadable", "none"):
        admin.execute("delete from app.entry_focus_scores where entry_id = %s", (w["entry"],))
        add_score(admin, w, band=ok)
    admin.execute("delete from app.entry_focus_scores where entry_id = %s", (w["entry"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        add_score(admin, w, band="maybe")
    with pytest.raises(psycopg.errors.CheckViolation):
        add_score(admin, w, matched={"term": "x"})


def test_an_entry_has_one_row_per_focus_version(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    add_score(admin, w)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_score(admin, w, band="none")
    second = add_focus_version(admin, w["case"], 2, w["expert"])
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
        " values (%s, %s, %s, 'none', 0)",
        (w["entry"], w["case"], second),
    )


def test_an_entry_or_a_version_of_another_case_is_refused(admin: psycopg.Connection, seed: Seed) -> None:
    w = world(admin, seed)
    other = seed.case(seed.org(members={w["expert"]: "owner"}), w["expert"], packs=LAUNCH.case_row())
    other_version = add_focus_version(admin, other, 1, w["expert"])
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
            " values (%s, %s, %s, 'none', 0)",
            (w["entry"], other, other_version),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
            " values (%s, %s, %s, 'none', 0)",
            (w["entry"], w["case"], other_version),
        )


def test_people_with_access_read_scores_and_nobody_writes_as_a_person(
    api_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    add_score(admin, w)
    for person, seen in ((w["expert"], 1), (w["stranger"], 0)):
        with psycopg.connect(api_dsn, autocommit=True) as conn:
            conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
            assert conn.execute(
                "select count(*) from app.entry_focus_scores where case_id = %s", (w["case"],)
            ).fetchone() == (seen,)
            for write in (
                "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
                " values (%s, %s, %s, 'none', 0)",
                "update app.entry_focus_scores set band = 'none' where case_id = %s",
                "delete from app.entry_focus_scores where case_id = %s",
            ):
                params = (w["entry"], w["case"], w["version"]) if write.startswith("insert") else (w["case"],)
                with pytest.raises(psycopg.Error):
                    conn.execute(write, params)


def test_the_worker_writes_only_inside_a_job_on_the_same_case(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    insert = (
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
        " values (%s, %s, %s, 'none', 0)"
    )
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute(insert, (w["entry"], w["case"], w["version"]))  # no job set
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(uuid.uuid4()),))
        with pytest.raises(psycopg.Error):
            conn.execute(insert, (w["entry"], w["case"], w["version"]))  # a job on another case
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute(insert, (w["entry"], w["case"], w["version"]))
        conn.execute(
            "update app.entry_focus_scores set band = 'possible', score = 0.7 where case_id = %s", (w["case"],)
        )
    assert admin.execute("select band from app.entry_focus_scores where case_id = %s", (w["case"],)).fetchone() == (
        "possible",
    )


def test_the_table_is_a_case_table_in_the_purge_order_before_the_entries(admin: psycopg.Connection) -> None:
    assert "entry_focus_scores" in CASE_TABLES and "entry_focus_scores" in PURGE_ORDER
    assert PURGE_ORDER.index("entry_focus_scores") < PURGE_ORDER.index("record_entries")
    row = admin.execute("select app.case_purge_order()").fetchone()
    assert row is not None and list(row[0]) == list(PURGE_ORDER)


def test_deleting_the_case_leaves_no_scores(admin: psycopg.Connection, worker_dsn: str, seed: Seed) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row())
    page = seed.page(case, seed.document(case), 1)
    w = {
        "expert": expert,
        "case": case,
        "entry": add_entry(admin, case, page, 1),
        "version": add_focus_version(admin, case, 1, expert),
    }
    add_score(admin, w)
    admin.execute("update app.cases set status = 'served' where id = %s", (case,))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (case, b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        conn.execute("select app.purge_case(%s)", (case,))
    assert admin.execute("select count(*) from app.entry_focus_scores where case_id = %s", (case,)).fetchone() == (0,)


def test_the_scoring_job_needs_the_read_action_and_is_a_bulk_kind(admin: psycopg.Connection) -> None:
    row = admin.execute("select action, interactive from app.job_kind_actions where kind = 'score_focus'").fetchone()
    assert row == ("page.read", False)
