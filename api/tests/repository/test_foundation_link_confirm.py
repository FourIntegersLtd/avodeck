"""`confirm_link` (contracts/fact_links.py) and the undo, bulk-check and point-from-fact actions (U-049)."""

from __future__ import annotations

import psycopg
import pytest

from app.core.auth.permissions import CASE_ACTIONS
from app.core.contracts.fact_links import confirm_link
from app.core.db import Database
from tests.support.contracts import add_fact, add_question
from tests.support.db import scope_for
from tests.support.seed import Seed


@pytest.mark.parametrize("action", ["undo_check", "bulk_check", "points_from_fact"])
def test_the_new_fact_actions_are_the_named_experts_alone(action: str) -> None:
    rule = CASE_ACTIONS[action]
    assert (set(rule.case_roles), rule.org, rule.step_up) == ({"named_expert"}, "none", False)


@pytest.mark.anyio
async def test_confirming_a_link_adds_it_once_and_audits_each_time(
    api_db: Database, seed: Seed, admin: psycopg.Connection
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert)
    document = seed.document(case)
    fact = add_fact(admin, case, seed.page(case, document, 1), status="verified")
    question = add_question(admin, case, status="confirmed")

    async with api_db.request(scope_for(expert)) as conn:
        first = await confirm_link(conn, case, fact, question)
    admin.execute("update app.fact_question_links set status = 'rejected' where id = %s", (first,))
    async with api_db.request(scope_for(expert)) as conn:
        assert await confirm_link(conn, case, fact, question) == first

    row = admin.execute(
        "select source, status, decided_by, decided_at is not null, version from app.fact_question_links"
        " where case_id = %s",
        (case,),
    ).fetchall()
    assert row == [("expert", "confirmed", expert, True, 3)]
    audited = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'link.added' and target = %s",
        (case, f"fact_question_link:{first}"),
    ).fetchone()
    assert audited == (2,)
