"""Slice F, WRONG-006: the "What I reviewed" appendix says how much the software could not read reliably, with the
figures of the slices that own them: the pages it listed no facts from (compared with the bundle screen's endpoint) and
the entries the sort could not read reliably (compared with its stored groups, page by page: no screen shows that count,
because it would say why an unread page is listed, seventh review C.1).
"""

from __future__ import annotations

import re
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
from tests.fixtures.report.focus import confirm_focus, draw_sample
from tests.fixtures.report.world import CLEAN, CRYPTO, Reads, World, app_for, build, make_ready
from tests.http.test_report_focus_scope import Answering, build_now, check_now, failed
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.ai import cell
from tests.support.contracts import add_fact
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

    def copy(
        self, page: uuid.UUID, status: str, by: uuid.UUID | None = None, *, original: uuid.UUID | None = None
    ) -> None:
        """A copy of `original`, the first page unless given. `by` is the person who suggested it; with nobody, the
        software did."""
        self.admin.execute(
            "update app.pages set duplicate_of_page_id = %s where id = %s",
            (original or self.w.pages[0], page),
        )
        self.admin.execute("update app.page_analysis set duplicate_status = %s where page_id = %s", (status, page))
        if by is not None:
            self.admin.execute(
                "update app.page_analysis set duplicate_by = %s, duplicate_at = now() where page_id = %s", (by, page)
            )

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


async def figures(client_for: ClientFor, admin: psycopg.Connection, w: World) -> tuple[int, int, int]:
    """Pages not read properly and pages with nothing to list, as the bundle screen shows them, and the entries the sort
    put with those not read reliably, without the pages set aside (taken out, replaced, or a confirmed copy)."""
    summary = await (await client_for(w.expert)).get(w.url("bundle/summary"))
    assert summary.status_code == 200, summary.text
    listed = summary.json()["no_facts"]
    row = admin.execute(
        "select count(*) from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id"
        " join app.pages p on p.id = e.page_id left join app.page_analysis a on a.page_id = p.id"
        " where s.case_id = %s and s.band = 'unreadable' and not p.quarantined and p.superseded_by_page_id is null"
        " and not (p.duplicate_of_page_id is not null and a.duplicate_status = 'confirmed')",
        (w.case,),
    ).fetchone()
    assert row is not None
    return len(listed["failed_pages"]), len(listed["empty_pages"]), row[0]


async def test_the_report_gives_the_same_figures_as_the_bundle_and_the_sort(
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
    b.copy(suggested, "suggested", world.expert)  # a copy only a person suggested: still counted
    replaced = b.page("not_in_words")
    b.fact(replaced, "rejected", "replaced")  # a second reading listed nothing in its place
    b.fact(b.page("ocr_failed"), "rejected", "reread")  # turned, and nothing could be read the second time
    # pages with nothing to list
    for empty_reason in (None, "no_facts", "few_words"):
        b.page(empty_reason)
    twice = b.page()
    b.fact(twice, "rejected", "duplicate")
    b.fact(twice, "rejected", "reread")  # the copy that stayed went too
    # counted nowhere: a page with a fact, one whose fact the expert rejected, one split in two, one whose fact was
    # listed twice, one not processed yet, and those set aside
    b.fact(b.page("not_in_words"))
    b.fact(b.page("ocr_failed"), "rejected")
    b.fact(b.page(), "rejected", "split")
    once = b.page()
    b.fact(once, "rejected", "duplicate")
    b.fact(once)
    b.page(analysed=False, unreadable=True, image_path="x")
    aside = [
        b.page("ocr_failed", unreadable=True, quarantined=True),
        b.page("ocr_failed", unreadable=True, superseded_by_page_id=world.pages[0]),
        b.page("ocr_failed", unreadable=True),
    ]
    b.copy(aside[2], "confirmed")
    b.copy(b.page("ocr_failed"), "suggested")  # a copy the software suggested: the screens show it as set aside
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

    assert await figures(client_for, admin, world) == (10, 4, 4)
    said = await built(client_for, worker_db, world)

    pages = (
        "Avodeck listed no facts from 14 pages: it could not read 10 pages properly, and it found nothing to list on"
        " 4 pages."
    )
    entries = (
        "Avodeck could not read 4 entries reliably: each is on a page that is handwritten or was"
        " hard for Avodeck to read. The searches may have missed words there."
    )
    about = (
        "These figures are about Avodeck's reading, not mine. They leave out pages set aside and the entries on them."
        " Pages and entries are counted separately, and one page can hold several entries."
    )
    left_out = (
        "Avodeck suggested 1 page with no facts listed as a copy of another page, which I have not confirmed."
        " Avodeck's count of pages with no facts listed does not include it; any entries on it are counted in the"
        " entry figures."
    )
    at = said.index(pages)
    assert said[at : at + 4] == [pages, entries, about, left_out]
    assert said[at - 1].startswith("Search ")  # beside the searches


async def test_before_the_records_are_sorted_nothing_is_said_of_the_entries(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    b = Bundle(seed, admin, world)
    confirm_focus(admin, world.case, world.expert, runs={})
    add_entry(admin, world.case, b.page("ocr_failed", unreadable=True), 1)

    said = await built(client_for, worker_db, world)
    assert await figures(client_for, admin, world) == (1, 0, 0)
    assert "Avodeck listed no facts from 1 page because it could not read it properly." in said
    assert "reliably" not in " ".join(said)


async def test_every_kind_of_page_is_counted_as_the_bundle_screen_counts_it(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    """Page by page, for each state of a page with each state of its facts. The reasons a fact is withdrawn come from
    the database's own list, so a new one is tried here too: a rule that changes on one side only fails this test."""
    from app.features.report.scope_unread import pages_with_no_facts

    row = admin.execute(
        "select pg_get_constraintdef(oid) from pg_constraint where conname = 'facts_withdrawn_reason_check'"
    ).fetchone()
    assert row is not None
    withdrawn = re.findall(r"'([a-z_]+)'::text", row[0])
    assert {"replaced", "reread", "split", "duplicate"} <= set(withdrawn)
    facts: list[tuple[str, str | None] | None] = [None, ("suggested", None), ("verified", None), ("rejected", None)]
    facts += [("rejected", reason) for reason in withdrawn]
    pages: list[dict[str, Any]] = [
        {"reason": reason}
        for reason in (
            *(None, "ocr_failed", "altered", "invalid_output", "not_in_words", "no_facts", "low_coverage"),
            *("few_words", "no_words", "another_reason"),
        )
    ]
    pages += [{"failed": True}, {"unreadable": True}, {"unreadable": True, "image_path": "x"}]
    pages += [{"analysed": False, **p} for p in ({}, {"unreadable": True}, {"unreadable": True, "image_path": "x"})]
    pages += [{"quarantined": True}, {"superseded_by_page_id": world.pages[0]}]
    b = Bundle(seed, admin, world)
    for state in pages:
        for fact in facts:
            page = b.page(**state)
            if fact is not None:
                b.fact(page, *fact)
    for status in ("suggested", "confirmed", "kept"):
        b.copy(b.page(), status)
    b.copy(b.page(), "suggested", world.expert)
    b.copy(b.page(), "suggested", original=b.page(quarantined=True))  # the page it copies was taken out: listed

    shown = (await (await client_for(world.expert)).get(world.url("bundle/summary"))).json()["no_facts"]
    async with worker_db.job(world.case) as conn:
        mine = await pages_with_no_facts(conn, world.case)
    assert shown["failed_pages"] and shown["empty_pages"]
    assert mine == (shown["failed_pages"], shown["empty_pages"])


async def test_another_case_with_the_same_records_does_not_change_the_figure(
    aconn: psycopg.AsyncConnection, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    """Two cases can share one bundle. The facts of the other are not this report's, whoever builds or signs it."""
    from app.features.report.scope_unread import pages_with_no_facts

    b = Bundle(seed, admin, world)
    page = b.page("no_facts")
    other = seed.case(world.org, world.expert, status="active", packs=world.combo.case_row())
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (world.case, other),
    )
    add_fact(admin, other, page, status="suggested", value="x")
    assert await pages_with_no_facts(aconn, world.case) == ([], [b.last])


async def test_a_page_the_software_reads_again_after_the_build_asks_for_a_new_build(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    """F135: the page's fact was taken back by the new reading, so the figure the report states is no longer true."""
    b = Bundle(seed, admin, world)
    page = b.page()
    b.fact(page)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    assert "review_scope_stated" not in failed(await check_now(client_for, worker_db, world))

    admin.execute(
        "update app.facts set status = 'rejected', withdrawn_reason = 'reread' where page_id = %s",
        (page,),
    )
    problems = failed(await check_now(client_for, worker_db, world))
    assert problems["review_scope_stated"]["fix"] == {"screen": "S16", "item": "build"}


async def test_a_copy_with_no_review_status_is_counted_as_the_bundle_screen_counts_it(
    client_for: ClientFor, worker_db: Database, seed: Seed, admin: psycopg.Connection, world: World
) -> None:
    """Nothing says such a copy was suggested or confirmed, so neither side calls it set aside."""
    from app.features.report.scope_unread import pages_with_no_facts

    b = Bundle(seed, admin, world)
    page = b.page("no_facts")
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (world.pages[0], page))
    shown = (await (await client_for(world.expert)).get(world.url("bundle/summary"))).json()["no_facts"]
    async with worker_db.job(world.case) as conn:
        mine = await pages_with_no_facts(conn, world.case)
    assert b.last in shown["empty_pages"]
    assert mine == (shown["failed_pages"], shown["empty_pages"])
