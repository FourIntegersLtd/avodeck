"""Migration 0382 (slice C): a question the expert added can be removed; it is kept, hidden from the app."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.seed import Seed

INSERT = (
    "insert into app.questions (case_id, number, text_verbatim, kind, source) values (%s, %s, %s, 'x', %s) returning id"
)


def as_person(dsn: str, person: uuid.UUID) -> psycopg.Connection:
    """The API's restricted role, acting for `person` (row-level security applies)."""
    conn = psycopg.connect(dsn, autocommit=True)
    conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
    return conn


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


def test_a_removed_question_is_hidden_kept_and_the_rest_renumbered(admin_dsn: str, api_dsn: str, seed: Seed) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        person, case, (added, letter, later) = make(seed, conn)
        with as_person(api_dsn, person) as expert:
            assert expert.execute("select app.question_remove(%s)", (added,)).fetchone() == (True,)
            seen = expert.execute("select id, number from app.questions where case_id = %s order by number", (case,))
            assert seen.fetchall() == [(letter, 1), (later, 2)]
        kept = conn.execute("select removed_at is not null from app.questions where id = %s", (added,)).fetchone()
        assert kept == (True,)


def test_a_question_from_the_letter_or_another_experts_case_is_not_removed(
    admin_dsn: str, api_dsn: str, seed: Seed
) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        _, case, (added, letter, _) = make(seed, conn)
        stranger, _, _ = make(seed, conn)
        with as_person(api_dsn, stranger) as other:
            assert other.execute("select app.question_remove(%s)", (added,)).fetchone() == (False,)
        owner = conn.execute("select named_expert_id from app.cases where id = %s", (case,)).fetchone()
        assert owner is not None
        with as_person(api_dsn, owner[0]) as expert:
            assert expert.execute("select app.question_remove(%s)", (letter,)).fetchone() == (False,)


def test_only_the_experts_own_question_can_change_its_words(admin_dsn: str, seed: Seed) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        _, _, (added, letter, _) = make(seed, conn)
        conn.execute("update app.questions set text_verbatim = 'Better words' where id = %s", (added,))
        with pytest.raises(psycopg.DatabaseError, match="keeps its exact words"):
            conn.execute("update app.questions set text_verbatim = 'Other words' where id = %s", (letter,))


@pytest.mark.parametrize(
    "written",
    [
        "insert into app.opinions (case_id, question_id, body) values (%s, %s, '\\x00')",
        "insert into app.range_notes (case_id, question_id, text) values (%s, %s, '\\x00')",
    ],
    ids=["opinion", "range note"],
)
def test_a_question_the_expert_has_written_on_is_not_removed(
    admin_dsn: str, api_dsn: str, seed: Seed, written: str
) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        person, case, (added, _, later) = make(seed, conn)
        conn.execute(written, (case, added))
        with as_person(api_dsn, person) as expert:
            with pytest.raises(psycopg.DatabaseError, match="question_has_writing"):
                expert.execute("select app.question_remove(%s)", (added,))
            seen = expert.execute("select number from app.questions where id in (%s, %s)", (added, later))
            assert sorted(seen.fetchall()) == [(1,), (3,)]
