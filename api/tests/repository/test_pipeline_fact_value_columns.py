"""0242: the database side of a sealed `facts.value`, before any code writes one.

The check log keeps the sealed copies and hashes them, the guards treat a sealed value like a plain one, and only
the worker may move a value from the plain column to the sealed one without counting it as a change. The
ciphertexts here are made-up bytes: the database cannot open them.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

PLAIN = "zz made up value"


def a_page(admin: psycopg.Connection, seed: Seed) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select p.id, p.bundle_id, 1, 'w1', 'sealed'::bytea, '{0,0,1,0,1,1,0,1}', 0.9, 'ocr'"
        " from app.pages p where p.id = %s",
        (page,),
    )
    return expert, case, page


def row(admin: psycopg.Connection, fact: uuid.UUID) -> tuple[Any, ...]:
    found = admin.execute(
        "select value, value_sealed, version, status, updated_at from app.facts where id = %s", (fact,)
    ).fetchone()
    assert found is not None
    return found


def test_a_fact_never_holds_both_a_plain_and_a_sealed_value(admin: psycopg.Connection, seed: Seed) -> None:
    _, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, PLAIN)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("update app.facts set value_sealed = 'x' where id = %s", (fact,))


async def test_the_worker_seals_a_checked_value_without_changing_the_fact(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed
) -> None:
    _, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, PLAIN, status="verified")
    before = row(admin, fact)
    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.job(case) as conn:
            await conn.execute("update app.facts set value = null, value_sealed = 'x' where id = %s", (fact,))
        after = row(admin, fact)
        assert (after[0], after[1]) == (None, b"x")
        assert after[2:] == before[2:]
        # Anything else about a sealed checked value still needs its row in the check log, for the worker too.
        for change in ("value_sealed = 'y'", "value_sealed = null"):
            with pytest.raises(psycopg.errors.Error, match="check log"):
                async with database.job(case) as conn:
                    await conn.execute(f"update app.facts set {change} where id = %s", (fact,))  # noqa: S608
    finally:
        await database.close()


async def test_the_running_app_moving_a_value_is_an_ordinary_change(
    admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    expert, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, PLAIN, status="suggested")
    async with api_db.request(scope_for(expert)) as conn:
        await conn.execute("update app.facts set value = null, value_sealed = 'x' where id = %s", (fact,))
    assert row(admin, fact)[2] == 2


def test_a_new_named_expert_gets_the_sealed_suggestion_back(admin: psycopg.Connection, seed: Seed) -> None:
    expert, case, page = a_page(admin, seed)
    other = seed.person()
    fact = insert_fact(admin, case, page, "zz_visit", {}, None, status="suggested")
    admin.execute("update app.facts set value_sealed = 'first' where id = %s", (fact,))
    admin.execute("update app.facts set status = 'edited', value_sealed = 'mine' where id = %s", (fact,))
    admin.execute(
        "insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value_sealed,"
        " new_value_sealed, old_word_ids, new_word_ids) values (%s, %s, %s, 'edit', 'first', 'mine', '{w1}', '{w1}')",
        (case, fact, expert),
    )
    admin.execute("update app.cases set named_expert_id = %s where id = %s", (other, case))
    assert row(admin, fact)[:2] == (None, b"first")
    logged = admin.execute(
        "select old_value_sealed, new_value_sealed, old_value, new_value from app.fact_verifications"
        " where fact_id = %s and action = 'reset'",
        (fact,),
    ).fetchone()
    assert logged == (b"mine", b"first", None, None)
    assert admin.execute("select app.fact_verifications_chain_ok(%s)", (case,)).fetchone() == (True,)


def test_the_log_hash_covers_the_sealed_values(admin: psycopg.Connection, seed: Seed) -> None:
    expert, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, PLAIN)
    admin.execute(
        "insert into app.fact_verifications (case_id, fact_id, person_id, action, new_value_sealed)"
        " values (%s, %s, %s, 'correct', 'mine')",
        (case, fact, expert),
    )
    changed = admin.execute(
        "select app.fact_verifications_hash(jsonb_populate_record(v, jsonb_build_object('new_value_sealed',"
        " '\\x00'))) <> v.hash from app.fact_verifications v where v.case_id = %s",
        (case,),
    ).fetchone()
    assert changed == (True,)


async def test_only_the_worker_can_list_the_cases_still_holding_plain_values(
    admin: psycopg.Connection, worker_dsn: str, api_db: Database, seed: Seed
) -> None:
    expert, case, page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, PLAIN)
    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.anonymous() as conn:
            cur = await conn.execute("select app.cases_with_plain_fact_values()")
            assert case in {r[0] for r in await cur.fetchall()}
    finally:
        await database.close()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with api_db.request(scope_for(expert)) as conn:
            await conn.execute("select app.cases_with_plain_fact_values()")


def test_the_backfill_job_kind_is_listed_for_the_bulk_queue(admin: psycopg.Connection) -> None:
    found = admin.execute(
        "select action, interactive from app.job_kind_actions where kind = 'seal_fact_values'"
    ).fetchone()
    assert found == ("case.reassign_named_expert", False)  # an owner or admin queues it on reassigning
