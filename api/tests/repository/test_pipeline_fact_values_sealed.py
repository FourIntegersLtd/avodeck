"""`facts.value` is sealed with the case key (decided 2026-10-18, like page text in 0025).

New facts are written sealed; older plain ones are sealed by the `seal_fact_values` job, which may be run
again and while the app is in use. Values are made up.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.pipeline import repo
from app.features.pipeline.repo import NewFact
from tests.support.db import scope_for
from tests.support.fact_values import cell_crypto, open_sealed
from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NAMED = "Zz Canary Person reports a cough"
CHECKED = "Zz Canary Person given advice"


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


def a_page(admin: psycopg.Connection, seed: Seed) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select p.id, p.bundle_id, n, 'w' || n, 'sealed'::bytea, '{0,0,1,0,1,1,0,1}', 0.9, 'ocr'"
        " from app.pages p, generate_series(1, 9) n where p.id = %s",
        (page,),
    )
    return expert, case, page


def columns(admin: psycopg.Connection, fact: uuid.UUID) -> dict[str, Any]:
    cur = admin.execute("select value, value_sealed, version, status from app.facts where id = %s", (fact,))
    row = cur.fetchone()
    assert row is not None
    return {"value": row[0], "sealed": row[1], "version": row[2], "status": row[3]}


async def test_a_new_fact_is_stored_sealed_and_never_plain(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, seed: Seed
) -> None:
    _, case, page = a_page(admin, seed)
    fact = NewFact("zz_visit", {}, NAMED, ["w1", "w2"], {"x": 0.0}, dt.date(2020, 2, 3), "printed")
    async with worker_db.job(case) as conn:
        await repo.store_extraction(
            conn, case, page, source_type=None, facts=[fact], sealed=None, needs_human=False, reason=None,
            task="T-07b", model_id="zz-model", prompt_version="zz",
        )  # fmt: skip
    fact_id = admin.execute("select id from app.facts where page_id = %s", (page,)).fetchone()[0]  # type: ignore[index]
    stored = columns(admin, fact_id)
    assert stored["value"] is None
    assert b"Canary" not in bytes(stored["sealed"])
    assert await open_sealed(admin_dsn, cell_crypto(), case, fact_id, None, stored["sealed"]) == NAMED


async def seal(worker_db: Database, case: uuid.UUID, **kw: Any) -> int:
    from app.features.pipeline.fact_seal import seal_batch

    async with worker_db.job(case) as conn:
        return await seal_batch(conn, cell_crypto(), case, **kw)


async def test_the_backfill_seals_every_plain_value_once_and_changes_nothing_else(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, seed: Seed
) -> None:
    _, case, page = a_page(admin, seed)
    ids = [
        insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="suggested"),
        insert_fact(admin, case, page, "zz_visit", {}, CHECKED, status="verified"),
        insert_fact(admin, case, page, "zz_visit", {}, "Zz refused", status="rejected"),
    ]
    empty = insert_fact(admin, case, page, "zz_visit", {}, None, status="suggested")
    before = {i: columns(admin, i) for i in [*ids, empty]}
    log = "select count(*) from app.fact_verifications where case_id = %s"
    logged = admin.execute(log, (case,)).fetchone()

    assert await seal(worker_db, case, limit=2) == 2  # stopped part way: the rest is taken up next time
    assert await seal(worker_db, case) == 1
    first = {i: columns(admin, i) for i in [*ids, empty]}
    assert await seal(worker_db, case) == 0  # run twice: nothing is sealed again

    assert {i: columns(admin, i) for i in [*ids, empty]} == first
    for i, value in zip(ids, [NAMED, CHECKED, "Zz refused"], strict=True):
        assert first[i]["value"] is None
        assert await open_sealed(admin_dsn, cell_crypto(), case, i, None, first[i]["sealed"]) == value
        assert (first[i]["version"], first[i]["status"]) == (before[i]["version"], before[i]["status"])
    assert first[empty] == before[empty]
    assert admin.execute(log, (case,)).fetchone() == logged


async def test_the_backfill_of_one_case_leaves_another_alone(
    admin: psycopg.Connection, worker_db: Database, seed: Seed
) -> None:
    _, case, page = a_page(admin, seed)
    _, other, other_page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="suggested")
    theirs = insert_fact(admin, other, other_page, "zz_visit", {}, NAMED, status="suggested")
    assert await seal(worker_db, case) == 1
    assert columns(admin, theirs)["value"] == NAMED


async def test_the_command_queues_one_job_for_each_case_with_plain_values(
    admin: psycopg.Connection, worker_db: Database, seed: Seed
) -> None:
    from app.features.pipeline.seal_values_cli import queue

    _, case, page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="suggested")
    assert case in await queue(worker_db, [case])
    jobs = "select count(*) from app.jobs where case_id = %s and kind = 'seal_fact_values'"
    assert admin.execute(jobs, (case,)).fetchone() == (1,)
    assert case not in await queue(worker_db, [case])  # one already waits
    await seal(worker_db, case)
    assert case not in await queue(worker_db)  # nothing left plain


async def test_the_app_cannot_swap_a_checked_value_for_a_sealed_one_without_a_log_row(
    admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    expert, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, CHECKED, status="verified")
    with pytest.raises(psycopg.errors.Error, match="check log"):
        async with api_db.request(scope_for(expert)) as conn:
            await conn.execute("update app.facts set value = null, value_sealed = 'x' where id = %s", (fact,))
    assert columns(admin, fact)["value"] == CHECKED
