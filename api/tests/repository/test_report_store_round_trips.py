"""Storing a built report's rows costs the same few database round trips however long the report is.

`_store_rows` sends every paragraph together, then every citation together (they point at the paragraphs). It was one
round trip a row, which the expert waited for on every "Check my report". What is stored is pinned too: numbering,
order, sections, links and the sealed words. Round trips are counted by the byte proxy of
`test_foundation_db_round_trips.py`. Made-up words only.
"""

# ruff: noqa: F811  (the counting proxy is that file's fixture)

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from app.core.contracts.facts import Fact
from app.core.db import Database
from app.features.report.assemble import (
    PARAGRAPH_PURPOSE,
    QUOTE_PURPOSE,
    VALUE_PURPOSE,
    Assembly,
    Block,
    Cited,
    Figure,
    Para,
)
from app.features.report.jobs import _store_rows, build_clips
from tests.fixtures.report.world import CRYPTO, Reads, World, build
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure  # noqa: F401  (fixture)
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

SECTIONS = ("zz_first", "zz_second")


@pytest.fixture
def api_dsn(worker_dsn: str) -> str:
    """The counting proxy stands in front of the worker's role here: only a job may write these rows."""
    return worker_dsn


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> World:
    return build(seed, admin, BOTH[0], Reads())


def draft(admin: psycopg.Connection, w: World, no: int) -> uuid.UUID:
    row = admin.execute(
        "insert into app.report_versions (case_id, version_no, type, display_name) values (%s, %s, 'main', 'zz')"
        " returning id",
        (w.case, no),
    ).fetchone()
    assert row is not None
    version: uuid.UUID = row[0]
    return version


def report(w: World, paragraphs: int, cites: int) -> Assembly:
    """Two sections of `paragraphs` each; every paragraph but the first of a section has `cites` citations, and the
    last of the second is a figure."""
    now = dt.datetime.now(dt.UTC)
    # The second fact has no value: it is stored as sealed empty words.
    facts = [
        Fact(
            id=fact,
            case_id=w.case,
            page_id=page,
            kind="zz_result",
            value=value,
            word_ids=["w1"],
            status="verified",
            version=version,
            created_at=now,
            updated_at=now,
        )
        for fact, page, value, version in ((w.plan, w.pages[0], "zz plan", 2), (w.result, w.pages[1], None, 3))
    ]
    cite_no = 0
    blocks = []
    for key in SECTIONS:
        paras = []
        for n in range(paragraphs):
            cited = []
            for _ in range(cites if n else 0):
                cite_no += 1
                cited.append(Cited(cite_no, facts[cite_no % 2], f"quote {cite_no}", 1 + cite_no % 2))
            paras.append(Para(f"{key} words {n}", w.question if n % 2 else None, cited, section=key))
        blocks.append(Block(key, paras))
    if paragraphs:
        blocks[-1].paragraphs[-1].figure = Figure(1, uuid.uuid4(), 1, "0" * 64, w.pages[0], [0.0, 0.0, 1.0, 1.0])
    return Assembly(style="page", language="en", blocks=blocks)


async def store(db: Database, turns: Turns, w: World, version: uuid.UUID, assembly: Assembly) -> int:
    """The round trips of storing the rows alone: not the transaction's own, nor the case key's."""
    async with db.job(w.case) as conn:
        await CRYPTO.key(conn, w.case, create=True)
        return await measure(turns, lambda: _store_rows(conn, CRYPTO, w.case, version, assembly))


async def open_db(counted: tuple[Callable[..., Database], Turns]) -> tuple[Database, Turns]:
    make, turns = counted
    db = make()
    await db.open()
    return db, turns


async def test_a_longer_report_costs_no_more_round_trips(
    counted: tuple[Callable[..., Database], Turns], admin: psycopg.Connection, world: World
) -> None:
    db, turns = await open_db(counted)
    trips = [
        await store(db, turns, world, draft(admin, world, no), report(world, paragraphs, cites))
        for no, (paragraphs, cites) in enumerate([(2, 1), (10, 3)], start=1)
    ]
    assert trips == [2, 2], "all the paragraphs, then all the citations (it was one trip a row)"


async def test_nothing_to_store_asks_nothing(
    counted: tuple[Callable[..., Database], Turns], admin: psycopg.Connection, world: World
) -> None:
    db, turns = await open_db(counted)
    assert await store(db, turns, world, draft(admin, world, 1), report(world, 0, 0)) == 0
    assert await store(db, turns, world, draft(admin, world, 2), report(world, 3, 0)) == 1, "paragraphs, no citations"


async def test_every_row_is_stored_as_the_report_has_it(
    counted: tuple[Callable[..., Database], Turns], admin: psycopg.Connection, world: World
) -> None:
    db, turns = await open_db(counted)
    version, assembly = draft(admin, world, 1), report(world, 4, 2)
    await store(db, turns, world, version, assembly)

    async def words(sealed: bytes, purpose: str) -> str:
        async with db.job(world.case) as conn:
            return (await CRYPTO.decrypt(conn, world.case, bytes(sealed), purpose=purpose)).decode()

    paragraphs = admin.execute(
        "select id, case_id, para_no, section, content_control_id, text, question_id from app.report_paragraphs"
        " where report_version_id = %s order by para_no",
        (version,),
    ).fetchall()
    printed = [(block.key, para) for block in assembly.blocks for para in block.paragraphs]
    got = [(r[1], r[2], r[3], r[4], await words(r[5], PARAGRAPH_PURPOSE), r[6]) for r in paragraphs]
    assert got == [
        (world.case, no, key, f"section:{key}", para.text, para.question_id)
        for no, (key, para) in enumerate(printed, start=1)
    ]
    [figure] = build_clips(assembly)["figures"]
    assert figure["para_no"] == len(printed) == paragraphs[-1][2], "a figure's line is found by the same number"

    citations = admin.execute(
        "select c.case_id, p.para_no, c.cite_no, c.fact_id, c.fact_version, c.page_id, c.value_snapshot,"
        " c.quote_verbatim from app.citations c join app.report_paragraphs p on p.id = c.paragraph_id"
        " and p.report_version_id = c.report_version_id where c.report_version_id = %s order by c.cite_no",
        (version,),
    ).fetchall()
    stored: list[tuple[Any, ...]] = [
        (*r[:6], await words(r[6], VALUE_PURPOSE), await words(r[7], QUOTE_PURPOSE)) for r in citations
    ]
    assert stored == [
        (world.case, no, c.cite_no, c.fact.id, c.fact.version, c.fact.page_id, c.fact.value or "", c.quote)
        for no, (_, para) in enumerate(printed, start=1)
        for c in para.cites
    ]
    assert len(stored) == 12


async def test_a_locked_version_still_takes_no_rows(
    counted: tuple[Callable[..., Database], Turns], admin: psycopg.Connection, world: World
) -> None:
    """The database looks at every row of the batch, and refuses them all (rule 8)."""
    db, turns = await open_db(counted)
    version = draft(admin, world, 1)
    with admin.transaction():
        admin.execute("set local session_replication_role = replica")
        admin.execute("update app.report_versions set locked_at = now() where id = %s", (version,))
    with pytest.raises(psycopg.errors.DatabaseError, match="built rows belong to a draft version"):
        await store(db, turns, world, version, report(world, 2, 1))
    row = admin.execute(
        "select count(*) from app.report_paragraphs where report_version_id = %s", (version,)
    ).fetchone()
    assert row == (0,)


async def test_a_refused_citation_leaves_no_paragraph_behind(
    counted: tuple[Callable[..., Database], Turns], admin: psycopg.Connection, world: World
) -> None:
    """The paragraphs are sent first and are taken; then the database refuses a citation (its entry is not in the
    records). The job's transaction goes back whole: no version, paragraph or citation is left half stored."""
    db, _ = await open_db(counted)
    assembly = report(world, 3, 1)
    last = assembly.blocks[-1].paragraphs[-1].cites[-1]
    last.fact = last.fact.model_copy(update={"id": uuid.uuid4()})
    version = uuid.uuid4()
    with pytest.raises(psycopg.errors.IntegrityError) as refused:
        async with db.job(world.case) as conn:
            await CRYPTO.key(conn, world.case, create=True)
            await conn.execute(
                "insert into app.report_versions (id, case_id, version_no, type, display_name)"
                " values (%s, %s, 1, 'main', 'zz')",
                (version, world.case),
            )
            await _store_rows(conn, CRYPTO, world.case, version, assembly)
    assert refused.value.diag.table_name == "citations", "the paragraphs had been taken by then"
    for table, column in (
        ("report_versions", "id"),
        ("report_paragraphs", "report_version_id"),
        ("citations", "report_version_id"),
    ):
        row = admin.execute(f"select count(*) from app.{table} where {column} = %s".encode(), (version,)).fetchone()
        assert row == (0,), table
