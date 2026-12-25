"""Slice F, WRONG-006: the "What I reviewed" appendix says how much the software could not read reliably, with the
figures the screens show: the pages it listed no facts from (the bundle screen) and the entries in the group "Could
not be read reliably" (the reading order). Each is compared here with what the owning slice's own endpoint answers.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.ai.kit import AiKit
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline.focus import Entry, Rules, score_entry
from app.features.report.jobs import build_report
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import confirm_focus
from tests.fixtures.report.world import CLEAN, CRYPTO, Reads, World, app_for, build, make_ready
from tests.http.test_report_focus_scope import Answering
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.ai import cell
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag_on")]


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads, storage: CaseFileStorage) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads, storage)


@pytest.fixture(autouse=True)
def model(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Answering())))
    yield
    configure(None)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
async def world(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, combo: Combo, reads: Reads
) -> World:
    w = build(seed, admin, combo, reads)
    await make_ready(seed, admin, aconn, w, reads, read_all=False, body=CLEAN)
    return w


@pytest.fixture
def flag_on(admin: psycopg.Connection) -> Iterator[None]:
    admin.execute("insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)")
    yield
    admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


class Bundle:
    """Pages 4 onwards, as the pipeline leaves them."""

    def __init__(self, seed: Seed, admin: psycopg.Connection, w: World) -> None:
        self.seed, self.admin, self.w, self.last = seed, admin, w, 3
        library = default_library()
        self.rules = Rules.from_pack(library.combine(*w.combo.codes))

    def page(self, reason: str | None = None, *, analysed: bool = True, failed: bool = False, **row: Any) -> uuid.UUID:
        self.last += 1
        page = self.seed.page(self.w.case, self.w.document, self.last)
        for column, value in row.items():
            self.admin.execute(f"update app.pages set {column} = %s where id = %s", (value, page))
        if analysed:
            self.admin.execute(
                "insert into app.page_analysis (page_id, bundle_id, reason, extracted_at, entries_failed_at)"
                " select id, bundle_id, %s, now(), case when %s then now() end from app.pages where id = %s",
                (reason, failed, page),
            )
        return page

    def fact(self, page: uuid.UUID, status: str = "suggested", withdrawn: str | None = None) -> None:
        row = self.admin.execute(
            "insert into app.facts (case_id, page_id, kind, value, word_ids, bbox)"
            " values (%s, %s, 'k1', 'x', '{p1w1}', '{}') returning id",
            (self.w.case, page),
        ).fetchone()
        assert row is not None
        if status != "suggested":
            self.admin.execute(
                "update app.facts set status = %s, withdrawn_reason = %s where id = %s", (status, withdrawn, row[0])
            )

    def copy(self, page: uuid.UUID, status: str) -> None:
        self.admin.execute(
            "update app.pages set duplicate_of_page_id = %s where id = %s",
            (self.w.pages[0], page),
        )
        self.admin.execute("update app.page_analysis set duplicate_status = %s where page_id = %s", (status, page))

    def entry(self, version: uuid.UUID, page: uuid.UUID, first: int = 1, *, core: bool = False) -> str:
        """An entry on `page` in the group the real sort puts it in, read from the page as it is; returns the group."""
        row = self.admin.execute(
            "select ocr_confidence, handwriting, unreadable from app.pages where id = %s", (page,)
        ).fetchone()
        assert row is not None
        confidence = None if row[0] is None else float(row[0])
        entry = add_entry(self.admin, self.w.case, page, first)
        found = score_entry(Entry(entry, page, "k1", None, confidence, bool(row[1]), bool(row[2]), ()), (), self.rules)
        self.admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, %s, 0, '[]'::jsonb, %s, %s)",
            (entry, self.w.case, version, found.band, core, "undated" if core else None),
        )
        return found.band


async def built(client_for: ClientFor, worker_db: Database, w: World) -> list[str]:
    client = await client_for(w.expert)
    queued = await client.post(w.url("report/build"))
    assert queued.status_code == 202, queued.text
    await build_report(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), w.case, "build_report", 1))
    found = await client.get(w.url("report/paragraphs"), params={"section": "review_scope"})
    assert found.status_code == 200, found.text
    return [p["text"] for p in found.json()["paragraphs"]]


async def screens(client_for: ClientFor, w: World) -> tuple[int, int, int]:
    """What the screens show: pages not read properly, pages with nothing to list, entries not read reliably."""
    client = await client_for(w.expert)
    summary = await client.get(w.url("bundle/summary"))
    piles = await client.get(w.url("entries"), params={"pile": "unreadable"})
    assert (summary.status_code, piles.status_code) == (200, 200), (summary.text, piles.text)
    listed = summary.json()["no_facts"]
    return len(listed["failed_pages"]), len(listed["empty_pages"]), piles.json()["counts"]["unreadable"]


async def test_the_report_gives_the_same_figures_as_the_bundle_and_the_reading_order(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    b = Bundle(seed, admin, world)
    version = confirm_focus(admin, world.case, world.expert)
    # pages it could not read properly
    for reason in ("ocr_failed", "altered", "invalid_output", "not_in_words"):
        b.page(reason)
    b.page("no_facts", failed=True)
    faint = b.page(unreadable=True)
    b.page(analysed=False, unreadable=True)  # lost to the parser: no picture and no reading
    suggested = b.page("ocr_failed")
    b.copy(suggested, "suggested")  # only suggested as a copy: still counted
    replaced = b.page("not_in_words")
    b.fact(replaced, "rejected", "replaced")  # a second reading listed nothing in its place
    # pages with nothing to list
    for empty_reason in (None, "no_facts", "few_words"):
        b.page(empty_reason)
    # counted nowhere: a page with a fact, one whose fact the expert rejected, one not processed yet, those set aside
    b.fact(b.page("not_in_words"))
    b.fact(b.page("ocr_failed"), "rejected")
    b.page(analysed=False, unreadable=True, image_path="x")
    aside = [
        b.page("ocr_failed", unreadable=True, quarantined=True),
        b.page("ocr_failed", unreadable=True, superseded_by_page_id=world.pages[0]),
        b.page("ocr_failed", unreadable=True),
    ]
    b.copy(aside[2], "confirmed")
    # entries: faint, handwritten and low-confidence pages, one of them to be read in full, and clear ones
    written = b.page(handwriting=True, ocr_confidence=0.99)
    b.fact(written)
    low = b.page(ocr_confidence=0.1)
    b.fact(low)
    clear = b.page(ocr_confidence=0.99)
    b.fact(clear)
    groups = [b.entry(version, p) for p in (faint, written, low, clear)]
    assert groups[:3] == ["unreadable"] * 3 and groups[3] != "unreadable"
    assert b.entry(version, written, 2, core=True) == "unreadable"
    assert [b.entry(version, p) for p in aside] == ["unreadable"] * 3
    add_entry(admin, world.case, written, 9)  # never sorted: in no group, and the report says so apart

    assert await screens(client_for, world) == (9, 3, 4)
    said = await built(client_for, worker_db, world)

    pages = (
        "The software listed no facts from 12 pages: it could not read 9 pages properly, and it found nothing to list"
        " on 3 pages."
    )
    entries = (
        'When the records were sorted, the software put 4 entries in the group "Could not be read reliably", because'
        " the page is handwritten or was hard for the software to read. The searches may have missed words there."
    )
    about = (
        "These figures are about the software's reading, not mine. Pages and entries are counted separately, and one"
        " page can hold several entries."
    )
    at = said.index(pages)
    assert said[at : at + 3] == [pages, entries, about]
    assert said[at - 1].startswith("Search ")  # beside the searches


async def test_before_the_records_are_sorted_nothing_is_said_of_the_entries(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    b = Bundle(seed, admin, world)
    confirm_focus(admin, world.case, world.expert, runs={})
    add_entry(admin, world.case, b.page("ocr_failed", unreadable=True), 1)

    said = await built(client_for, worker_db, world)
    assert await screens(client_for, world) == (1, 0, 0)
    assert "The software listed no facts from 1 page because it could not read it properly." in said
    assert "Could not be read reliably" not in " ".join(said)
