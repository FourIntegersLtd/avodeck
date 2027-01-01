"""The report's page manifest and what stops a signature (ADR 0050 section 4): one row for every page, made from
the shared contracts in a fixed number of queries; each open item, and the event that settles it."""

from __future__ import annotations

import ast
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection, AsyncCursor

from app.features.report import manifest as manifests
from tests.fixtures.report.focus import read_via_entry, serve_page
from tests.fixtures.report.manifest import (
    check_page,
    cite_page,
    disposition,
    needs,
    own_eyes,
    processed,
    region,
)
from tests.fixtures.report.world import Reads, World, build
from tests.support.contracts import add_fact, add_report_version
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, reads: Reads) -> World:
    return build(seed, admin, BOTH[1], reads)


@pytest.fixture
def draft(admin: psycopg.Connection, world: World) -> uuid.UUID:
    """A draft that cites pages 1 and 2."""
    version = add_report_version(admin, world.case)
    cite_page(admin, world, world.pages[0], world.plan, version)
    cite_page(admin, world, world.pages[1], world.result, version)
    return version


@asynccontextmanager
async def person(dsn: str, who: uuid.UUID, counted: list[str] | None = None) -> AsyncIterator[AsyncConnection]:
    class Counting(AsyncCursor[Any]):
        async def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
            if counted is not None:
                counted.append(str(query))
            return await super().execute(query, *args, **kwargs)

    async with await AsyncConnection.connect(dsn, cursor_factory=Counting) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(who),))
        if counted is not None:
            counted.clear()
        yield conn


async def build_for(dsn: str, w: World, reads: Reads, counted: list[str] | None = None) -> manifests.Manifest:
    async with person(dsn, w.expert, counted) as conn:
        return await manifests.build_manifest(conn, w.case, reads=reads)


async def opened(dsn: str, w: World, reads: Reads) -> dict[str, manifests.SigningItem]:
    return {i.code: i for i in manifests.signable(await build_for(dsn, w, reads))}


async def test_the_manifest_has_one_row_for_every_page(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world, failed=(3,))
    found = await build_for(api_dsn, world, reads)
    assert [r.page_no for r in found.rows] == [1, 2, 3]
    assert [r.state for r in found.rows] == ["checked", "checked", "failed"]
    assert [r.relied for r in found.rows] == [True, True, False]
    assert [r.reads["named_expert"] for r in found.rows] == ["read", "read", "unread"]
    assert [r.citable_facts for r in found.rows] == [1, 1, 0]
    assert re.fullmatch("[0-9a-f]{64}", found.hash)
    assert (await build_for(api_dsn, world, reads)).hash == found.hash


async def test_the_manifest_takes_the_same_number_of_queries_for_10_and_200_pages(
    seed: Seed, admin: psycopg.Connection, api_dsn: str, reads: Reads
) -> None:
    taken = []
    for size in (10, 200):
        w = build(seed, admin, BOTH[1], reads)
        for n in range(4, size + 1):
            page = seed.page(w.case, w.document, n)
            reads.rows.add((w.case, page, n, w.expert))
        version = add_report_version(admin, w.case)
        cite_page(admin, w, w.pages[0], w.plan, version)
        for page in [r[1] for r in reads.rows if r[0] == w.case and r[2] > 3][: size // 2]:  # many cited pages
            cite_page(admin, w, page, add_fact(admin, w.case, page, status="verified", value="zz"), version)
        counted: list[str] = []
        found = await build_for(api_dsn, w, reads, counted)
        assert len(found.rows) == size
        taken.append(len(counted))
    assert taken[0] == taken[1]


async def test_processing_that_is_not_complete_is_open_until_it_is(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    check_page(admin, world.pages[0])
    item = (await opened(api_dsn, world, reads))["processing_incomplete"]
    assert (item.count, item.pages) == (2, [2, 3])
    for page in world.pages[1:]:
        check_page(admin, page)
    assert "processing_incomplete" in await opened(api_dsn, world, reads)  # the case is not `ready` yet
    admin.execute("update app.cases set processing_state = 'ready' where id = %s", (world.case,))
    assert await opened(api_dsn, world, reads) == {}


async def test_a_failed_page_is_open_until_it_is_checked_by_eye(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world, failed=(3,))
    item = (await opened(api_dsn, world, reads))["failed_page_unchecked"]
    assert (item.count, item.pages) == (1, [3])
    own_eyes(admin, world.case, world.pages[2], world.assistant, "illegible")  # not relied on: a delegate's will do
    assert await opened(api_dsn, world, reads) == {}


async def test_a_delegates_own_eyes_check_does_not_clear_a_page_relied_on(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world, failed=(2,))
    own_eyes(admin, world.case, world.pages[1], world.assistant)
    assert (await opened(api_dsn, world, reads))["failed_page_unchecked"].pages == [2]
    own_eyes(admin, world.case, world.pages[1], world.expert)
    assert set(await opened(api_dsn, world, reads)) == {"failed_page_cited"}  # checked, and still not to be cited


@pytest.mark.parametrize(
    ("need", "code"),
    [("conflict", "open_conflict"), ("possible_duplicate", "open_duplicate"), ("incomplete", "open_incomplete")],
)
async def test_an_open_fact_on_a_cited_page_is_open_until_settled(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID, need: str, code: str
) -> None:
    processed(admin, world)
    needs(admin, world.unread, need)  # page 3 is not cited
    assert await opened(api_dsn, world, reads) == {}
    needs(admin, world.plan, need)
    item = (await opened(api_dsn, world, reads))[code]
    assert (item.count, item.pages) == (1, [1])
    needs(admin, world.plan)
    assert await opened(api_dsn, world, reads) == {}


async def test_late_facts_on_a_page_read_are_open_until_acknowledged(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world)
    needs(admin, world.unread, "late")  # the named expert has not read page 3
    assert await opened(api_dsn, world, reads) == {}
    needs(admin, world.plan, "late")
    assert (await opened(api_dsn, world, reads))["late_facts_unacknowledged"].pages == [1]
    async with person(api_dsn, world.expert) as conn:
        from app.core.contracts.page_reviews import page_result_hash, page_results

        facts = await page_results(conn, world.case, world.pages[0])
        digest = await page_result_hash(conn, world.case, world.pages[0])
    admin.execute(
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids,"
        " fact_versions, result_hash) values (%s, %s, %s, 0, %s, %s, %s)",
        (world.case, world.pages[0], world.expert, [f for f, _ in facts], [v for _, v in facts], digest),
    )
    needs(admin, world.plan)
    assert await opened(api_dsn, world, reads) == {}


async def test_a_region_on_a_cited_page_is_open_until_it_has_a_disposition(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world)
    region(admin, world.pages[2])
    rid = region(admin, world.pages[0])
    item = (await opened(api_dsn, world, reads))["region_undecided"]
    assert (item.count, item.pages) == (1, [1])
    disposition(admin, world.case, world.pages[0], world.expert, rid, "unresolved_disclosed")
    assert await opened(api_dsn, world, reads) == {}


async def test_a_failed_page_is_disclosed_and_never_cited(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world, failed=(3,))
    own_eyes(admin, world.case, world.pages[2], world.expert, "partly_legible")
    found = await build_for(api_dsn, world, reads)
    row = found.rows[2]
    assert (row.limitation, row.relied) == (True, False)
    assert manifests.signable(found) == []
    cite_page(admin, world, world.pages[2], world.unread, draft)  # a real citation
    item = (await opened(api_dsn, world, reads))["failed_page_cited"]
    assert (item.count, item.pages) == (1, [3])
    said = " ".join(manifests.statement_lines(found, "en"))
    assert "could not be processed automatically: 3" in said


def test_the_manifest_module_reads_no_other_slices_table() -> None:
    theirs = (
        "pages facts page_regions processing_revisions page_stage_results fact_possible_duplicates"
        " late_fact_acknowledgements fact_resolutions region_dispositions own_eyes_checks page_reads"
        " page_analysis ocr_words record_entries documents"
    ).split()
    source = Path(manifests.__file__).read_text()
    text = " ".join(str(n.value) for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant))
    assert [t for t in theirs if re.search(rf"\bapp\.{t}\b", text)] == []


async def test_the_statement_counts_only_the_latest_whole_page_check(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world)
    rid = region(admin, world.pages[0])
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome, region_id)"
        " values (%s, %s, %s, 0, %s, 'partly_legible', %s)",
        (world.case, world.pages[0], world.expert, "b" * 64, rid),
    )
    for person_id in (world.expert, world.assistant):
        own_eyes(admin, world.case, world.pages[1], person_id, "legible")
        own_eyes(admin, world.case, world.pages[1], person_id, "illegible")
    lines = manifests.statement_lines(await build_for(api_dsn, world, reads), "en")
    by_eye = [line for line in lines if "by eye" in line or "assisting" in line]
    assert len(by_eye) == 2, by_eye  # one for the expert, one for the assistant
    assert all(line.endswith("illegible: 2") for line in by_eye), by_eye


async def test_a_region_replaced_by_a_later_run_is_neither_open_nor_disclosed(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world)
    undecided, disclosed = region(admin, world.pages[0]), region(admin, world.pages[1])
    disposition(admin, world.case, world.pages[1], world.expert, disclosed, "unresolved_disclosed")
    admin.execute("update app.page_regions set superseded_at = now() where id = any(%s)", ([undecided, disclosed],))
    found = await build_for(api_dsn, world, reads)
    assert manifests.signable(found) == []
    assert "unresolved" not in " ".join(manifests.statement_lines(found, "en"))
    assert [r.limitation for r in found.rows] == [False, False, False]


async def test_a_page_read_through_an_entry_is_counted_once(
    admin: psycopg.Connection, api_dsn: str, world: World, reads: Reads, draft: uuid.UUID
) -> None:
    processed(admin, world)
    read_via_entry(admin, world.case, world.pages[2], world.expert)
    reads.rows.add((world.case, world.pages[2], 3, world.expert))
    said = " ".join(manifests.statement_lines(await build_for(api_dsn, world, reads), "en"))
    assert "I read 2 pages in full" in said and "1 page as read from an entry" in said
    assert "I have read 2 pages" in said and "I have read 3 pages" not in said


@pytest.mark.parametrize("opened_first", [False, True])
@pytest.mark.parametrize("reason", ["ocr_failed", "extraction_failed"])
async def test_a_failed_page_checked_by_eye_is_not_also_said_to_be_unread(
    admin: psycopg.Connection,
    api_dsn: str,
    world: World,
    reads: Reads,
    draft: uuid.UUID,
    reason: str,
    opened_first: bool,
) -> None:
    processed(admin, world)
    admin.execute(
        "update app.pages set state = 'failed', state_reason = %s, unreadable = %s where id = %s",
        (reason, reason == "ocr_failed", world.pages[2]),
    )
    reads.rows.discard((world.case, world.pages[2], 3, world.expert))
    if opened_first:
        serve_page(admin, world.pages[2], world.expert)
    own_eyes(admin, world.case, world.pages[2], world.assistant)
    unread = ("did not open", "but did not read", "have not read", "not opened", "not read")
    before = " ".join(manifests.statement_lines(await build_for(api_dsn, world, reads), "en"))
    assert any(words in before for words in unread), before  # someone else's eyes are not the expert's
    own_eyes(admin, world.case, world.pages[2], world.expert, "illegible")
    said = " ".join(manifests.statement_lines(await build_for(api_dsn, world, reads), "en"))
    assert not any(words in said for words in unread), said
    assert "I read 2 pages in full" in said and "read all of them" not in said
    assert "checked by eye and found illegible: 3" in said
    assert "could not be processed automatically: 3" in said
