"""Slice F, "How you used Avodeck" on screen 16: the panel opens on a 900-page case (QA of 25 December 2026, WRONG-012).

Row-level security on `ai_calls` works out the person's access again for every row it reads, and a long case has
thousands of AI calls, so the summary of them ran past the API's limit on one statement and the panel was always a
503. The panel's work must not grow with the case: a fixed number of statements, and none that checks access row by
row. A read is weighed in database pages touched, not in seconds, so a slow machine cannot fail it.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any, cast

import psycopg
import pytest
from fastapi import FastAPI
from psycopg import AsyncConnection

from app.core.config import DEFAULT_API_STATEMENT_TIMEOUT_MS
from app.core.contracts.reading import PageReads
from app.core.db import Database
from app.features.report.assemble import ai_tasks_used, methodology
from tests.fixtures.report.world import CRYPTO, Reads, World, app_for, build
from tests.support.db import ClientFor, scope_for
from tests.support.files import local_storage
from tests.support.packs import BOTH
from tests.support.report_big_case import BigCase, analyze, drop_words, fill_big_case
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

COMBO = BOTH[1]
QUERIES = 17  # the whole request, with signing in and the access check
PAGES = 900


@pytest.fixture
async def limited_db(api_dsn: str) -> AsyncIterator[Database]:
    """The API's database with the limit on one statement that production has."""
    database = Database(api_dsn, max_size=2, statement_timeout_ms=DEFAULT_API_STATEMENT_TIMEOUT_MS)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
async def app(limited_db: Database, auth_env: dict[str, str]) -> AsyncIterator[FastAPI]:
    storage = await local_storage(auth_env)
    yield app_for(limited_db, auth_env, COMBO, cast(Reads, PageReads()), storage)
    await storage.aclose()


async def grown(seed: Seed, admin: psycopg.Connection, admin_dsn: str, pages: int) -> tuple[World, BigCase]:
    w = build(seed, admin, COMBO, Reads())
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as aconn:
        big = await fill_big_case(admin, aconn, CRYPTO, w.case, w.expert, pages=pages, words_per_page=8, paragraphs=8)
    drop_words(admin, big)
    return w, big


def queries(headers: Any) -> int:
    found = re.search(r"queries=(\d+)", headers["server-timing"])
    assert found is not None
    return int(found[1])


async def test_the_panel_opens_on_900_pages_with_no_more_queries_than_on_ten(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    counts = []
    for pages in (10, PAGES):
        w, big = await grown(seed, admin, admin_dsn, pages)
        got = await (await client_for(w.expert)).get(w.url("report/methodology"))
        assert got.status_code == 200, got.text
        counts.append(queries(got.headers))
        found = got.json()
        assert found["pages_total"] == len(w.pages) + pages - big.set_aside
        assert sum(t["calls"] for t in found["tasks"]) == big.ai_calls + 1  # and the one of the small world
    assert counts[0] == counts[1] <= QUERIES


class Weighed:
    """A connection that first asks the database how many of its pages each statement touches."""

    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn
        self.touched: list[int] = []

    async def execute(self, query: str, params: Any = None) -> Any:
        cur = await self.conn.execute("explain (analyze, buffers, timing off, format json) " + query, params)  # noqa: S608
        row = await cur.fetchone()
        assert row is not None
        plan = row[0][0]["Plan"]
        self.touched.append(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"])
        return await self.conn.execute(query, params)


async def test_no_statement_of_the_panel_checks_access_once_for_each_row(
    api_db: Database, seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    """One access check is weighed in the same database first. A statement that made one for each page (or AI call, of
    which there are four a page) would weigh `PAGES` of them; reading the rows themselves is a small part of that."""
    w, _ = await grown(seed, admin, admin_dsn, PAGES)
    analyze(admin)
    async with api_db.request(scope_for(w.expert)) as conn:
        weighed = Weighed(conn)
        for _ in range(2):  # the first also loads the catalogue
            await weighed.execute("select app.can_access_case(%s, 'case.view_content')", (w.case,))
        one_check = weighed.touched[-1]
        weighed.touched.clear()
        await methodology(cast(AsyncConnection, weighed), w.case, PageReads(), ai_tasks_used)
    assert one_check > 20  # or the limit below would mean nothing
    assert len(weighed.touched) >= 6
    assert max(weighed.touched) < one_check * PAGES / 2, (one_check, weighed.touched)
