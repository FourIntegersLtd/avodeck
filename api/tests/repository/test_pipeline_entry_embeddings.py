"""Slice A: `entry_embeddings` (migration 0155, decision 0048): one vector for each record entry.

- A vector belongs to the bundle, like its entry: the cases that share a bundle share it, others see nothing.
- People read with the case's view access and never write; the worker writes inside a job on a case of the bundle.
- It goes with its entry, when the page's entries are read again and when the case is deleted. An entry whose words
  change (a card split in two) loses its vector, so an old one is never compared for the new words.
- The table holds a vector and ids, never text.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.case_tables import BUNDLE_SCOPED_TABLES, CASE_TABLES, PURGE_ORDER
from tests.repository.test_pipeline_focus_scores_table import world as case_with_an_entry
from tests.support.seed import Seed

ADD = (
    "insert into app.entry_embeddings (entry_id, bundle_id, model, embedding) values (%(entry)s, %(bundle)s,"
    " 'zz-model', array_fill(0.1::real, array[384])::extensions.vector)"
)


def world(admin: psycopg.Connection, seed: Seed) -> dict[str, uuid.UUID]:
    w = case_with_an_entry(admin, seed)
    row = admin.execute("select bundle_id from app.cases where id = %s", (w["case"],)).fetchone()
    assert row is not None
    return {**w, "bundle": row[0]}


def count(conn: psycopg.Connection, entry: uuid.UUID) -> int:
    row = conn.execute("select count(*) from app.entry_embeddings where entry_id = %s", (entry,)).fetchone()
    assert row is not None
    return int(row[0])


def share(admin: psycopg.Connection, owner: uuid.UUID, other: uuid.UUID) -> None:
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (owner, other),
    )


def test_it_holds_ids_and_a_vector_and_no_text(admin: psycopg.Connection) -> None:
    columns = {
        r[0]
        for r in admin.execute(
            "select column_name from information_schema.columns"
            " where table_schema = 'app' and table_name = 'entry_embeddings'"
        ).fetchall()
    }
    assert columns == {"entry_id", "bundle_id", "model", "embedding", "created_at", "updated_at"}


def test_an_entry_has_one_vector_and_only_in_its_own_bundle(admin: psycopg.Connection, seed: Seed) -> None:
    w, other = world(admin, seed), world(admin, seed)
    admin.execute(ADD, w)
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(ADD, w)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(ADD, {**other, "bundle": w["bundle"]})


def test_people_with_access_to_a_case_of_the_bundle_read_it_and_nobody_writes(
    api_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w, sharing = world(admin, seed), world(admin, seed)
    admin.execute(ADD, w)
    with psycopg.connect(api_dsn, autocommit=True) as conn:
        for person, seen in ((w["expert"], 1), (w["stranger"], 0), (sharing["expert"], 0)):
            conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
            assert count(conn, w["entry"]) == seen
            for statement in (
                ADD,
                "update app.entry_embeddings set model = 'zz' where entry_id = %(entry)s",
                "delete from app.entry_embeddings where entry_id = %(entry)s",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement, w)
        share(admin, w["case"], sharing["case"])
        assert count(conn, w["entry"]) == 1, "a case that shares the bundle shares its vectors"


def test_the_worker_writes_only_inside_a_job_on_a_case_of_the_bundle(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w, other = world(admin, seed), world(admin, seed)
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(ADD, w)
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(other["case"]),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(ADD, w)
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute(ADD, w)
        conn.execute("update app.entry_embeddings set model = 'zz-new' where entry_id = %(entry)s", w)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # it goes only with its entry
            conn.execute("delete from app.entry_embeddings where entry_id = %(entry)s", w)
    assert count(admin, w["entry"]) == 1


def test_it_goes_when_its_entry_goes_or_its_words_change(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed
) -> None:
    w = world(admin, seed)
    admin.execute(ADD, w)
    with psycopg.connect(worker_dsn, autocommit=True) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(w["case"]),))
        conn.execute("update app.record_entries set event_date = '2031-04-02' where id = %(entry)s", w)
        assert count(admin, w["entry"]) == 1, "a date does not change what the entry says"
        conn.execute("update app.record_entries set last_n = last_n + 1 where id = %(entry)s", w)
        assert count(admin, w["entry"]) == 0
        admin.execute(ADD, w)
        conn.execute("delete from app.record_entries where id = %(entry)s", w)
    assert count(admin, w["entry"]) == 0


def test_deleting_the_case_leaves_none_and_another_bundle_keeps_its_own(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    assert all("entry_embeddings" in names for names in (CASE_TABLES, BUNDLE_SCOPED_TABLES, PURGE_ORDER))
    w, kept = world(admin, seed), world(admin, seed)
    for each in (w, kept):
        admin.execute(ADD, each)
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
    assert row is not None and row[0]["entry_embeddings"] == 1, "the deletion counts it by name"
    assert count(admin, w["entry"]) == 0 and count(admin, kept["entry"]) == 1
