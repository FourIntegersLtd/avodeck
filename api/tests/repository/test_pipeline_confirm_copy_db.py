"""`page.confirm_duplicate`: only the named expert confirms a copy, in the matrix and in the database."""

from __future__ import annotations

import itertools
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app.core.auth.permissions import CASE_ACTIONS, CASE_ROLES, ORG_KINDS, ORG_ROLES
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
ACTION = "page.confirm_duplicate"
MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"


def test_the_code_gives_confirming_to_the_named_expert_alone() -> None:
    assert CASE_ACTIONS[ACTION] == CASE_ACTIONS["fact.verify"]


def test_the_database_matrix_answers_like_the_code(admin: psycopg.Connection) -> None:
    sql = "select app.case_action_allowed(%s, %s, %s, %s)"
    for case_role, org_role, kind in itertools.product((*CASE_ROLES, None), (*ORG_ROLES, None), ORG_KINDS):
        got = admin.execute(sql, (ACTION, case_role, org_role, kind)).fetchone()
        want = admin.execute(sql, ("fact.verify", case_role, org_role, kind)).fetchone()
        assert got == want, (case_role, org_role, kind)


async def test_the_database_refuses_a_confirmation_from_an_assistant(
    admin: psycopg.Connection, seed: Seed, api_db: Database
) -> None:
    expert, assistant = seed.person(), seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    seed.case_member(case_id, assistant, "assistant", added_by=expert)
    page_id = seed.page(case_id, seed.document(case_id), 1)
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id)"
        " values (%s, (select bundle_id from app.cases where id = %s))",
        (page_id, case_id),
    )
    change = "update app.page_analysis set duplicate_status = %s where page_id = %s"
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with api_db.request(scope_for(assistant)) as conn:
            await conn.execute(change, ("confirmed", page_id))
    async with api_db.request(scope_for(assistant)) as conn:
        assert (await conn.execute(change, ("suggested", page_id))).rowcount == 1
    async with api_db.request(scope_for(expert)) as conn:
        assert (await conn.execute(change, ("confirmed", page_id))).rowcount == 1


def test_the_guard_refuses_nobody_until_the_matrix_knows_the_action(
    admin: psycopg.Connection, admin_dsn: str, seed: Seed
) -> None:
    """The guard (0166) can be live before the migration that adds the action (9023) lands."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    page_id = seed.page(case_id, seed.document(case_id), 1)
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id)"
        " values (%s, (select bundle_id from app.cases where id = %s))",
        (page_id, case_id),
    )
    (without,) = tuple((MIGRATIONS / "down").glob("9023_*.sql"))
    # Only the database's own superuser may act as another login, which is what the guard looks at.
    superuser = make_conninfo(admin_dsn, user="supabase_admin")
    with psycopg.connect(superuser) as conn:
        conn.execute(without.read_text())  # the matrix as it is before 9023, for this transaction only
        conn.execute("set local session authorization app_api")
        conn.execute("select set_config('app.person_id', %s, true)", (str(expert),))
        changed = conn.execute(
            "update app.page_analysis set duplicate_status = 'confirmed' where page_id = %s", (page_id,)
        ).rowcount
        conn.rollback()
    assert changed == 1
