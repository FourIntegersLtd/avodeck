"""Slice B, screen S10 (N-011): the couldn't-read queue also names the pages that were read but hard to read.

A hard page is one the pipeline flagged for a person to check (the pages the reader says "may have missed
something" on). Pages already in the queue, typed out, set aside or of no relevance are not named.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from app.features.reader import repo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def case(seed: Seed) -> uuid.UUID:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    return seed.case(org, expert, status="active")


@pytest.fixture
async def conn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


async def test_only_the_hard_pages_still_to_look_at_are_named(
    conn: psycopg.AsyncConnection, admin: psycopg.Connection, seed: Seed, case: uuid.UUID
) -> None:
    doc = seed.document(case)
    pages = {n: seed.page(case, doc, n) for n in (1, 2, 3, 4, 5, 6)}
    for n in (2, 3, 4, 5, 6):
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, needs_human) select id, bundle_id, true from app.pages where id = %s"
            " on conflict (page_id) do update set needs_human = true",
            (pages[n],),
        )
    admin.execute("update app.pages set unreadable = true where id = %s", (pages[3],))
    admin.execute("update app.pages set quarantined = true where id = %s", (pages[4],))
    admin.execute("update app.pages set relevance = 'nothing' where id = %s", (pages[5],))

    assert await repo.hard_page_numbers(conn, case) == [2, 6]
