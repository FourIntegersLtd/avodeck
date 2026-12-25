"""The support query that lists cases the account switch froze with focused review off (docs/runbooks, PR #441): it is
run here word for word, so a change to the tables cannot leave the runbook wrong."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import psycopg
import pytest

from tests.support.seed import Seed

RUNBOOK = Path(__file__).resolve().parents[3] / "docs" / "runbooks" / "focus-frozen-cases.md"


def query() -> str:
    [sql] = re.findall(r"```sql\n(.*?)```", RUNBOOK.read_text(), re.S)
    return str(sql)


def confirmed(admin: psycopg.Connection, case: uuid.UUID, expert: uuid.UUID) -> None:
    admin.execute(
        "insert into app.focus_versions (case_id, version, confirmed_by, snapshot) values (%s, 1, %s, '{}'::jsonb)",
        (case, expert),
    )


def listed(admin: psycopg.Connection) -> dict[uuid.UUID, tuple[object, ...]]:
    """What the runbook's statements return, run one after another as an operator pastes them."""
    found: dict[uuid.UUID, tuple[object, ...]] = {}
    cur = admin.execute(query().encode())
    while True:
        if cur.description:
            names = [c.name for c in cur.description]
            assert names == ["case_id", "organisation_id", "status", "focus_confirmed_on"], "ids, status, date only"
            found = {row[0]: row for row in cur.fetchall()}
        if not cur.nextset():
            return found


def test_it_lists_only_cases_left_off_without_anyone_pressing_the_switch(
    seed: Seed, admin: psycopg.Connection
) -> None:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    frozen, pressed, on, unused, deleted = (seed.case(org, expert, status="active") for _ in range(5))
    for case in (frozen, pressed, on, deleted):
        confirmed(admin, case, expert)
    admin.execute("update app.focus_case_choices set enabled = (case_id = %s) where case_id = any(%s)", (on, [
        frozen, pressed, on, unused, deleted
    ]))
    admin.execute(
        "insert into app.audit_log (person_id, action, target, case_id) values (%s, 'focus.choice_changed',"
        " %s, %s)",
        (expert, f"focus_choice:{pressed}", pressed),
    )
    admin.execute("set session_replication_role = replica")
    admin.execute("update app.cases set status = 'deleted' where id = %s", (deleted,))
    admin.execute("set session_replication_role = default")
    found = listed(admin)
    assert {frozen, pressed, on, unused, deleted} & set(found) == {frozen}
    assert found[frozen][1:3] == (org, "active")


def test_it_cannot_change_anything() -> None:
    sql = query().lower()
    assert "read only" in sql
    assert not re.search(r"\b(insert|update|delete|alter|drop|truncate|grant)\b", re.sub(r"'[^']*'", "", sql))


@pytest.mark.parametrize("word", ["label", "name", "email", "snapshot"])
def test_it_reads_no_column_that_could_hold_patient_text(word: str) -> None:
    assert not re.search(rf"\b\w*{word}\b", query().lower())
