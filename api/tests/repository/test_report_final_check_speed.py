"""Slice F, screen 17 on a 900-page case (QA of 25 December 2026, ROUGH-019): the last final check opens without the
work growing with the case.

The screen waits for `GET .../report/final-check/latest`. It asked for one report sentence at a time, one statement for
each tone warning; it asked for the same whole lists (pages, entries, piles, the core) again for each check; and
row-level security on the pages the expert had opened worked out their access again for every page. Statements are
counted, and so are the rows their plans worked out access for one at a time: neither seconds nor database pages, which
change with the machine and with the plan the database happens to choose.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, cast

import psycopg
import pytest
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

import app.main  # noqa: F401 - every slice registers its entry points
from app.core.ai.kit import AiKit
from app.core.auth.access import check_case_access
from app.core.contracts.reading import PageReads, served_page_ids
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.report.jobs import build as build_draft
from app.features.report.jobs import check
from app.features.report.routes_build import report
from app.features.report.routes_final_check import latest_final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import draw_sample, serve_page, set_choice
from tests.fixtures.report.world import CRYPTO, Reads, World, build, make_ready
from tests.http.test_report_focus_second_pass import flag  # noqa: F401
from tests.repository.test_report_sign_current import Answering, aconn, storage, worker_db  # noqa: F401
from tests.support.ai import cell
from tests.support.db import scope_for
from tests.support.packs import BOTH
from tests.support.report_big_case import analyze, fill_big_case
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag")]

COMBO = BOTH[1]
STATEMENTS = 60  # the slow answer took 212, and one more for each warning
PAGES = 900
FOCUSED = pytest.mark.parametrize("focused", [False, True], ids=["every-page", "focused"])


def access_checks(node: dict[str, Any]) -> int:
    """How many rows a plan asked `can_access_case` or `can_access_bundle` about, by its own count of rows."""
    asks = any("can_access_" in value for value in node.values() if isinstance(value, str))
    looked = node["Actual Loops"] * (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) if asks else 0
    return round(looked) + sum(access_checks(below) for below in node.get("Plans", []))


class _Cursor:
    """A cursor opened by the code under test, whose statements are written down like the connection's own."""

    def __init__(self, asked: Asked, opened: Any) -> None:
        self.asked, self.opened = asked, opened

    async def __aenter__(self) -> _Cursor:
        self.cur = await self.opened.__aenter__()
        return self

    async def __aexit__(self, *error: Any) -> None:
        await self.opened.__aexit__(*error)

    async def execute(self, query: str, params: Any = None) -> Any:
        await self.asked.note(query, params)
        return await self.cur.execute(query, params)

    async def fetchall(self) -> Any:
        return await self.cur.fetchall()

    @property
    def description(self) -> Any:
        return self.cur.description


class Asked:
    """A connection that writes down each statement and how many rows it checked access for one by one."""

    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn
        self.statements: list[tuple[str, str]] = []
        self.row_checks: dict[str, int] = {}

    async def note(self, query: str, params: Any) -> None:
        cur = await self.conn.execute("explain (analyze, timing off, format json) " + query, params)
        row = await cur.fetchone()
        assert row is not None
        self.statements.append((query, repr(params)))
        if checks := access_checks(row[0][0]["Plan"]):
            self.row_checks[query] = checks

    async def execute(self, query: str, params: Any = None) -> Any:
        await self.note(query, params)
        return await self.conn.execute(query, params)

    def cursor(self, **options: Any) -> Any:
        return _Cursor(self, self.conn.cursor(**options))


@dataclass
class Opened:
    w: World
    api_db: Database
    asked: Asked

    async def latest(self) -> Any:
        async with self.api_db.request(scope_for(self.w.expert)) as conn:
            access = await check_case_access(conn, self.w.case, "case.view_content")
            await CRYPTO.warm(conn, self.w.case)
            self.asked = Asked(conn)
            pack = default_library().combine(*COMBO.codes)
            return await latest_final_check(
                self.w.case, access, cast(AsyncConnection, self.asked), CRYPTO, pack, PageReads()
            )

    async def report(self) -> Any:
        async with self.api_db.request(scope_for(self.w.expert)) as conn:
            access = await check_case_access(conn, self.w.case, "case.view_content")
            await CRYPTO.warm(conn, self.w.case)
            self.asked = Asked(conn)
            pack = default_library().combine(*COMBO.codes)
            return await report(self.w.case, access, cast(AsyncConnection, self.asked), pack, CRYPTO)


@pytest.fixture(autouse=True)
def services(storage: CaseFileStorage) -> Iterator[None]:  # noqa: F811
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=PageReads(), kit=AiKit(cell(), Answering())))
    yield
    configure(None)


@pytest.fixture
async def job_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=1)
    await database.open()
    yield database
    await database.close()


async def checked(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    api_db: Database,
    job_db: Database,
    *,
    pages: int,
    warnings: int,
    focused: bool,
) -> Opened:
    """A case the expert has opened and read page by page, built and checked, with so many tone warnings: one on each
    of the report's first sentences."""
    w = build(seed, admin, COMBO, Reads())
    await make_ready(seed, admin, aconn, w, Reads())
    big = await fill_big_case(
        admin, aconn, CRYPTO, w.case, w.expert, pages=pages, words_per_page=8, paragraphs=8, unread_every=0
    )
    every = [*w.pages, *big.pages.values()]
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) select %s, p, %s, 20"
        " from unnest(%s::uuid[]) p",
        (w.case, w.expert, w.pages),
    )
    admin.execute(
        "insert into app.page_pictures_served (page_id, person_id) select p, %s from unnest(%s::uuid[]) p",
        (w.expert, every),
    )
    set_choice(admin, w.case, w.expert, focused)
    if focused:
        rows = admin.execute(
            "select entry_id from app.entry_focus_scores where case_id = %s and band = 'none' and not core limit 50",
            (w.case,),
        ).fetchall()
        draw_sample(
            admin, w.case, big.focus_version, w.expert, ["not_relevant"] * len(rows), entries=[r[0] for r in rows]
        )
    async with job_db.job(w.case) as conn:
        version = await build_draft(conn, w.case, None)
        await check(conn, w.case, None)
    warn(admin, version, warnings)
    analyze(admin)
    return Opened(w, api_db, cast(Asked, None))


def warn(admin: psycopg.Connection, version: uuid.UUID, count: int) -> None:
    rows: Sequence[Any] = admin.execute(
        "select id, para_no, section from app.report_paragraphs where report_version_id = %s order by para_no limit %s",
        (version, count),
    ).fetchall()
    assert len(rows) == count
    found = [
        {
            "paragraph_id": str(paragraph),
            "para_no": n,
            "section": section,
            "question_id": None,
            "type": "tone",
            "start": 0,
            "end": 1,
        }
        for paragraph, n, section in rows
    ]
    admin.execute("update app.final_check_runs set warnings = %s where report_version_id = %s", (Jsonb(found), version))


@FOCUSED
async def test_the_last_check_takes_as_many_statements_on_900_pages_as_on_ten(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    api_db: Database,
    job_db: Database,
    focused: bool,
) -> None:
    counts = []
    for pages, warnings in ((10, 2), (PAGES, 10)):
        case = await checked(seed, admin, aconn, api_db, job_db, pages=pages, warnings=warnings, focused=focused)
        run = await case.latest()
        assert run.current is True, "every comparison ran: an out-of-date answer stops at the first difference"
        assert len(run.warnings) == warnings and all(len(x.words) == 1 for x in run.warnings)
        counts.append(len(case.asked.statements))
        again = [query for (query, _), n in Counter(case.asked.statements).items() if n > 1]
        assert again == [], "the same question is asked once"
        assert case.asked.row_checks == {}, "access is worked out once for a statement, not for each row"
        await case.report()
        counts.append(len(case.asked.statements))
    assert counts[:2] == counts[2:]
    assert counts[0] <= STATEMENTS


async def test_the_rows_checked_one_by_one_are_counted(seed: Seed, admin: psycopg.Connection, api_db: Database) -> None:
    """The count above can see the fault: row-level security on the table of opened pages, asked directly."""
    w = build(seed, admin, COMBO, Reads())
    for page in w.pages:
        serve_page(admin, page, w.expert)
    async with api_db.request(scope_for(w.expert)) as conn:
        asked = Asked(conn)
        found = await served_page_ids(cast(AsyncConnection, asked), w.case, w.expert)
    assert found == set(w.pages)
    assert list(asked.row_checks.values()) == [3]


async def test_the_check_of_what_was_read_does_not_open_the_facts_it_may_cite(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    api_db: Database,
    job_db: Database,
) -> None:
    """The facts a report may cite are no part of what the expert has read: whether the answer still stands needs
    none of them, nor the citations (the statement for the facts is the one that looks at the corrected words)."""
    case = await checked(seed, admin, aconn, api_db, job_db, pages=10, warnings=1, focused=True)
    assert (await case.latest()).current is True
    asked = [query for query, _ in case.asked.statements]
    assert [q for q in asked if "app.word_corrections" in q or "from app.citations" in q] == []
