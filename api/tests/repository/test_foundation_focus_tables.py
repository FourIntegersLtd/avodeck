"""The focus tables (decision 0039, migrations 0077-0079): the issues in play for a case, the words used to find
them in the records, and the confirmed versions of both.

- Issues and terms follow their state machines (state-machines.md; `core/state_machines.py` holds the same edges),
  keep their exact words, and are never deleted.
- Only the named expert writes them through the API role (`question.confirm`); anyone who can see the case's content
  reads them; a person with no access sees nothing (rule 9). The worker may suggest within its job's case.
- A focus version is append-only and numbered 1, 2, 3 ... per case.
- Deleting a case removes all three (purge order).
"""

from __future__ import annotations

import itertools
import uuid

import psycopg
import pytest

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from app.core.state_machines import FOCUS_ISSUE_STATUS_TRANSITIONS, FOCUS_TERM_STATUS_TRANSITIONS
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.seed import Seed

ISSUE_STATUSES = ("suggested", "confirmed", "edited", "removed")
ISSUE_EDGES = {
    ("suggested", "confirmed"),
    ("suggested", "edited"),
    ("suggested", "removed"),
    ("confirmed", "edited"),
    ("confirmed", "removed"),
    ("edited", "removed"),
    ("removed", "confirmed"),
    ("removed", "edited"),
}
TERM_STATUSES = ("suggested", "accepted", "removed")
TERM_EDGES = {("suggested", "accepted"), ("suggested", "removed"), ("accepted", "removed"), ("removed", "accepted")}
TABLES = ("focus_issues", "focus_terms", "focus_versions")


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    p = {n: seed.person() for n in ("expert", "assistant", "viewer", "outsider")}
    org = seed.org(kind="team", members={p["expert"]: "owner"})
    seed.org(kind="personal", members={p["outsider"]: "owner"})
    p["case"] = seed.case(org, p["expert"], members={p["assistant"]: "assistant", p["viewer"]: "viewer"})
    return p


def as_person(dsn: str, person: uuid.UUID) -> psycopg.Connection:
    conn = psycopg.connect(dsn)
    conn.execute("select set_config('app.person_id', %s, false)", (str(person),))
    return conn


# --- the state machines ---------------------------------------------------------------------------


def test_the_code_and_the_tests_hold_the_same_edges() -> None:
    assert {(a, b) for a, to in FOCUS_ISSUE_STATUS_TRANSITIONS.items() for b in to} == ISSUE_EDGES
    assert {(a, b) for a, to in FOCUS_TERM_STATUS_TRANSITIONS.items() for b in to} == TERM_EDGES


@pytest.mark.parametrize(
    ("start", "target"),
    sorted(
        (a, b) for a, b in itertools.product(ISSUE_STATUSES, ISSUE_STATUSES) if a != b and (a, b) not in ISSUE_EDGES
    ),
)
def test_database_refuses_an_undocumented_issue_transition(
    admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str
) -> None:
    issue = add_focus_issue(admin, world["case"], status=start)
    with pytest.raises(psycopg.Error) as err:
        admin.execute("update app.focus_issues set status = %s where id = %s", (target, issue))
    assert err.value.sqlstate == "AV409"


@pytest.mark.parametrize(("start", "target"), sorted(ISSUE_EDGES))
def test_database_allows_every_documented_issue_transition(
    admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str
) -> None:
    issue = add_focus_issue(admin, world["case"], status=start)
    admin.execute("update app.focus_issues set status = %s where id = %s", (target, issue))


@pytest.mark.parametrize(
    ("start", "target"),
    sorted((a, b) for a, b in itertools.product(TERM_STATUSES, TERM_STATUSES) if a != b and (a, b) not in TERM_EDGES),
)
def test_database_refuses_an_undocumented_term_transition(
    admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str
) -> None:
    issue = add_focus_issue(admin, world["case"])
    term = add_focus_term(admin, world["case"], issue, "codeine", status=start)
    with pytest.raises(psycopg.Error) as err:
        admin.execute("update app.focus_terms set status = %s where id = %s", (target, term))
    assert err.value.sqlstate == "AV409"


@pytest.mark.parametrize(("start", "target"), sorted(TERM_EDGES))
def test_database_allows_every_documented_term_transition(
    admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str
) -> None:
    issue = add_focus_issue(admin, world["case"])
    term = add_focus_term(admin, world["case"], issue, "codeine", status=start)
    admin.execute("update app.focus_terms set status = %s where id = %s", (target, term))


# --- exact words and versions ---------------------------------------------------------------------


def test_an_issue_keeps_its_exact_words_and_starts_suggested_unless_the_expert_adds_it(
    admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    issue = add_focus_issue(admin, world["case"])
    admin.execute("update app.focus_issues set status = 'edited', confirmed_text = 'Tidied' where id = %s", (issue,))
    for change in ("text_verbatim = 'Other'", "case_id = gen_random_uuid()", "origin = 'expert'", "number = 9"):
        with pytest.raises(psycopg.Error) as err:
            admin.execute(f"update app.focus_issues set {change} where id = %s", (issue,))  # noqa: S608
        assert err.value.sqlstate in ("AV409", "23503"), change
    with pytest.raises(psycopg.Error) as err:
        admin.execute(
            "insert into app.focus_issues (case_id, number, text_verbatim, origin, status)"
            " values (%s, 2, 'Q', 'letter', 'confirmed')",
            (world["case"],),
        )
    assert err.value.sqlstate == "AV409"
    mine = add_focus_issue(admin, world["case"], number=3, origin="expert")
    assert admin.execute("select status, version from app.focus_issues where id = %s", (mine,)).fetchone() == (
        "confirmed",
        1,
    )


def test_every_change_adds_a_version_to_an_issue_and_a_term(
    admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    issue = add_focus_issue(admin, world["case"])
    term = add_focus_term(admin, world["case"], issue, "codeine", status="suggested")
    admin.execute("update app.focus_issues set status = 'confirmed' where id = %s", (issue,))
    admin.execute("update app.focus_terms set status = 'accepted' where id = %s", (term,))
    assert admin.execute("select version from app.focus_issues where id = %s", (issue,)).fetchone() == (2,)
    assert admin.execute("select version from app.focus_terms where id = %s", (term,)).fetchone() == (2,)


def test_a_term_keeps_its_words_and_its_issue(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    issue, other = add_focus_issue(admin, world["case"]), add_focus_issue(admin, world["case"], number=2)
    term = add_focus_term(admin, world["case"], issue, "codeine", status="suggested")
    for change, value in (("term", "'morphine'"), ("issue_id", f"'{other}'"), ("origin", "'ai'")):
        with pytest.raises(psycopg.Error) as err:
            admin.execute(f"update app.focus_terms set {change} = {value} where id = %s", (term,))  # noqa: S608
        assert err.value.sqlstate == "AV409", change


def test_a_term_must_sit_on_an_issue_of_its_own_case(
    admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    org = seed.org(kind="personal", members={world["outsider"]: "owner"})
    elsewhere = seed.case(org, world["outsider"])
    issue = add_focus_issue(admin, elsewhere)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_focus_term(admin, world["case"], issue, "codeine")


def test_origin_and_pack_topic_agree(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    issue = add_focus_issue(admin, world["case"])
    with pytest.raises(psycopg.errors.CheckViolation):  # a pack term names its topic
        admin.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin) values (%s, %s, 'x', 'pack')",
            (world["case"], issue),
        )
    with pytest.raises(psycopg.errors.CheckViolation):  # an expert's own term names none
        admin.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin, pack_topic_key, status)"
            " values (%s, %s, 'x', 'expert', 'zz_topic', 'accepted')",
            (world["case"], issue),
        )


def test_focus_versions_count_up_per_case_and_never_change(
    admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    first = add_focus_version(admin, world["case"], 1, world["expert"])
    add_focus_version(admin, world["case"], 2, world["expert"])
    for bad in (2, 4):
        with pytest.raises(psycopg.Error):
            add_focus_version(admin, world["case"], bad, world["expert"])
    with pytest.raises(psycopg.Error) as err:
        admin.execute("update app.focus_versions set snapshot = '{}' where id = %s", (first,))
    assert err.value.sqlstate == "AV409"
    with pytest.raises(psycopg.Error) as err:
        admin.execute("delete from app.focus_versions where id = %s", (first,))
    assert err.value.sqlstate == "AV409"


# --- access ---------------------------------------------------------------------------------------


def test_only_the_named_expert_writes_and_anyone_with_content_access_reads(
    api_dsn: str, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    issue = add_focus_issue(admin, world["case"])
    add_focus_term(admin, world["case"], issue, "codeine")
    add_focus_version(admin, world["case"], 1, world["expert"])
    for person, sees in (("expert", 1), ("assistant", 1), ("viewer", 1), ("outsider", 0)):
        with as_person(api_dsn, world[person]) as conn:
            for table in TABLES:
                count = conn.execute(f"select count(*) from app.{table}").fetchone()  # noqa: S608
                assert count == (sees,), (person, table)
    for person, changes in (("assistant", 0), ("viewer", 0), ("outsider", 0), ("expert", 1)):
        with as_person(api_dsn, world[person]) as conn:
            cur = conn.execute("update app.focus_issues set status = 'confirmed' where id = %s", (issue,))
            assert cur.rowcount == changes, person
    for person in ("assistant", "viewer", "outsider"):
        with as_person(api_dsn, world[person]) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "insert into app.focus_issues (case_id, number, text_verbatim, origin) values (%s, 5, 'x', 'expert')",
                (world["case"],),
            )
        with as_person(api_dsn, world[person]) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "insert into app.focus_versions (case_id, version, snapshot, confirmed_by) values (%s, 2, '{}', %s)",
                (world["case"], world[person]),
            )


def test_the_expert_confirms_a_version_and_cannot_edit_or_delete_it(
    api_dsn: str, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    with as_person(api_dsn, world["expert"]) as conn:
        conn.execute(
            "insert into app.focus_versions (case_id, version, snapshot, confirmed_by) values (%s, 1, '{}', %s)",
            (world["case"], world["expert"]),
        )
        conn.commit()
        for statement in ("update app.focus_versions set version = 7", "delete from app.focus_versions"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
            conn.rollback()
    for table in ("focus_issues", "focus_terms"):
        with as_person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"delete from app.{table}")  # noqa: S608


def test_the_worker_reads_and_suggests_only_inside_its_case(
    worker_dsn: str, admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    issue = add_focus_issue(admin, world["case"])
    add_focus_version(admin, world["case"], 1, world["expert"])
    other_org = seed.org(kind="personal", members={world["outsider"]: "owner"})
    other_case = seed.case(other_org, world["outsider"])
    other_issue = add_focus_issue(admin, other_case)
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        assert conn.execute("select count(*) from app.focus_issues").fetchone() == (1,)
        assert conn.execute("select count(*) from app.focus_versions").fetchone() == (1,)
        conn.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin, pack_topic_key)"
            " values (%s, %s, 'codeine', 'pack', 'zz_topic')",
            (world["case"], issue),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "insert into app.focus_versions (case_id, version, snapshot, confirmed_by) values (%s, 2, '{}', %s)",
                (world["case"], world["expert"]),
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "insert into app.focus_terms (case_id, issue_id, term, origin) values (%s, %s, 'x', 'expert')",
                (other_case, other_issue),
            )


# --- deleting a case ------------------------------------------------------------------------------


def test_the_focus_tables_are_case_tables_and_purge_in_order() -> None:
    assert set(TABLES) <= CASE_TABLES
    order = list(PURGE_ORDER)
    assert order.index("focus_terms") < order.index("focus_issues") < order.index("instruction_versions")
    assert order.index("focus_versions") < order.index("cases")


def test_deleting_the_case_leaves_no_focus_rows(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    issue = add_focus_issue(admin, world["case"])
    add_focus_term(admin, world["case"], issue, "codeine")
    add_focus_version(admin, world["case"], 1, world["expert"])
    for step in ("processing", "active", "served"):  # the case state machine allows no jump from draft
        admin.execute("update app.cases set status = %s where id = %s", (step, world["case"]))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, 'zz-key')"
        " on conflict (case_id) do nothing",
        (world["case"], b"wrapped"),
    )
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world["case"]),))
        conn.execute("select app.purge_case(%s)", (world["case"],))
    for table in TABLES:
        left = admin.execute(f"select count(*) from app.{table} where case_id = %s", (world["case"],)).fetchone()  # noqa: S608
        assert left == (0,), table
