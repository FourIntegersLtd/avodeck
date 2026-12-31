"""Slice A: one answer about a page can list the same fact twice; it is stored once (FR-22).

The same fact is the same kind, value, words on the page, date and details. Anything that differs in one of them is
another fact and stays, because each needs its own check. Values are made up.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.pipeline import repo
from app.features.pipeline.repo import NewFact
from tests.support.fact_values import cell_crypto, open_now
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BOX = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
FACT = NewFact(
    "zz_visit", {"zz_who": "Zz One", "zz_note": None}, "Zz Review", ["w1", "w2"], BOX, dt.date(2020, 2, 3), "printed"
)


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def stored(admin: psycopg.Connection, db: Database, seed: Seed, facts: list[NewFact]) -> list[tuple[Any, ...]]:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page: uuid.UUID = seed.page(case, seed.document(case), 1)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select p.id, p.bundle_id, n, 'w' || n, 'sealed'::bytea, '{0,0,1,0,1,1,0,1}', 0.9, 'ocr'"
        " from app.pages p, generate_series(1, 9) n where p.id = %s",
        (page,),
    )
    async with db.job(case) as conn:
        await repo.store_extraction(
            conn,
            case,
            page,
            source_type=None,
            facts=facts,
            sealed=None,
            needs_human=False,
            reason=None,
            task="T-07b",
            model_id="zz-model",
            prompt_version="zz",
        )
    rows = admin.execute(
        "select id, value_sealed, word_ids, fields from app.facts where page_id = %s", (page,)
    ).fetchall()
    return [(open_now(admin, cell_crypto(), case, i, sealed), words, fields) for i, sealed, words, fields in rows]


@pytest.mark.parametrize(
    "again",
    [
        FACT,
        replace(FACT, value="zz  review"),
        replace(FACT, word_ids=["w2", "w1"]),
        replace(FACT, fields={"zz_who": "Zz One", "zz_note": "", "zz_other": None}),
    ],
    ids=["identical", "spacing_and_case", "order_of_words", "empty_details"],
)
async def test_a_fact_listed_twice_in_one_answer_is_stored_once(
    admin: psycopg.Connection, worker_db: Database, seed: Seed, again: NewFact
) -> None:
    assert await stored(admin, worker_db, seed, [FACT, again]) == [(FACT.value, FACT.word_ids, FACT.fields)]


@pytest.mark.parametrize(
    "other",
    [
        replace(FACT, word_ids=["w8", "w9"]),
        replace(FACT, word_ids=["w1", "w2", "w3"]),
        replace(FACT, kind="zz_other"),
        replace(FACT, value="Zz Recall"),
        replace(FACT, event_date=dt.date(2020, 2, 4)),
        replace(FACT, date_basis="inferred"),
        replace(FACT, fields={"zz_who": "Zz Two"}),
        replace(FACT, fields={}),
    ],
    ids=["other_words", "more_words", "kind", "value", "date", "date_basis", "details", "fewer_details"],
)
async def test_a_fact_that_differs_in_anything_stays(
    admin: psycopg.Connection, worker_db: Database, seed: Seed, other: NewFact
) -> None:
    assert len(await stored(admin, worker_db, seed, [FACT, other])) == 2
