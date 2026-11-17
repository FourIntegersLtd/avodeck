"""Slice A: which facts count towards an entry's fact kinds when it is scored for the focus (decision 0039).

A fact the expert rejected is not a fact of that kind: it must not lower the similarity a page needs to be `possible`
(0.60 down to 0.45). `suggested`, `verified` and `edited` facts count (migration 0008 allows no other status, so a
filter on a status facts never have, such as `withdrawn`, lets rejected ones through). Made-up words only.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.db import Database
from app.features.pipeline import focus_repo
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BBOX = '{"x0": 0, "y0": 0, "x1": 1, "y1": 1}'


def add_fact(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, kind: str, status: str) -> None:
    row = admin.execute(
        "insert into app.facts (case_id, page_id, kind, value, word_ids, bbox) values (%s, %s, %s, 'x', %s, %s)"
        " returning id",
        (case, page, kind, ["w1"], BBOX),
    ).fetchone()
    assert row is not None
    if status != "suggested":
        admin.execute("update app.facts set status = %s where id = %s", (status, row[0]))


async def test_a_rejected_fact_does_not_count_towards_the_kinds_of_a_page(
    admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    document = seed.document(case)
    pages = {s: seed.page(case, document, n) for n, s in enumerate(("suggested", "verified", "edited", "rejected"), 1)}
    for status, page in pages.items():
        add_fact(admin, case, page, "result", status)
    async with api_db.request(scope_for(expert)) as conn:
        got = await focus_repo.fact_words(conn, case)
    assert {s: [k for k, _ in got.get(p, [])] for s, p in pages.items()} == {
        "suggested": ["result"],
        "verified": ["result"],
        "edited": ["result"],
        "rejected": [],
    }
