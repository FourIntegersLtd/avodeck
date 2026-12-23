"""Migration 0382 (slice C): a question the expert added can be removed; it is kept, hidden from the app."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.seed import Seed

INSERT = (
    "insert into app.questions (case_id, number, text_verbatim, kind, source) values (%s, %s, %s, 'x', %s)"
    " returning id"
)


def as_person(conn: psycopg.Connection, person: uuid.UUID) -> None:
    conn.execute("set role app_api")
    conn.execute("select set_config('app.person_id', %s, false)", (str(person),))


def make(seed: Seed, conn: psycopg.Connection) -> tuple[uuid.UUID, uuid.UUID, list[uuid.UUID]]:
    person = seed.person()
    org = seed.org(kind="personal", members={person: "owner"})
    case = seed.case(org, person, status="active")
    ids = []
    for number, source in enumerate(("expert", "letter", "expert"), start=1):
        row = conn.execute(INSERT, (case, number, f"Question {number}", source)).fetchone()
        assert row is not None
        ids.append(row[0])
    return person, case, ids


def test_a_removed_question_is_hidden_kept_and_the_rest_renumbered(admin_dsn: str, seed: Seed) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        person, case, (added, letter, later) = make(seed, conn)
        as_person(conn, person)
        assert conn.execute("select app.question_remove(%s)", (added,)).fetchone() == (True,)
        seen = conn.execute("select id, number from app.questions where case_id = %s order by number", (case,))
        assert seen.fetchall() == [(letter, 1), (later, 2)]
        conn.execute("reset role")
        kept = conn.execute("select removed_at is not null from app.questions where id = %s", (added,)).fetchone()
        assert kept == (True,)


def test_a_question_from_the_letter_or_another_experts_case_is_not_removed(admin_dsn: str, seed: Seed) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        _, _, (added, letter, _) = make(seed, conn)
        person, _, _ = make(seed, conn)
        as_person(conn, person)
        assert conn.execute("select app.question_remove(%s)", (added,)).fetchone() == (False,)
        conn.execute("reset role")
        owner = conn.execute(
            "select c.named_expert_id from app.cases c join app.questions q on q.case_id = c.id where q.id = %s",
            (added,),
        ).fetchone()
        assert owner is not None
        as_person(conn, owner[0])
        assert conn.execute("select app.question_remove(%s)", (letter,)).fetchone() == (False,)


def test_only_the_experts_own_question_can_change_its_words(admin_dsn: str, seed: Seed) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        _, _, (added, letter, _) = make(seed, conn)
        conn.execute("update app.questions set text_verbatim = 'Better words' where id = %s", (added,))
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("update app.questions set text_verbatim = 'Other words' where id = %s", (letter,))
