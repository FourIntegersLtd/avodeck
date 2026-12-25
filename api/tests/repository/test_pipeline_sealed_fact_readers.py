"""Sealed `facts.value`: the readers open it, nothing reads it empty, and the code runs before 0242 too.

Values are made up."""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from app.core.ai.ocr import OcrPage, OcrWord
from app.core.contracts import fact_values
from app.core.contracts.facts import citable_facts
from app.core.crypto import CryptoError
from app.core.db import Database
from app.features.pipeline import repo
from app.features.pipeline.repo import NewFact
from tests.repository.test_pipeline_fact_values_sealed import NAMED, a_page, columns, seal
from tests.support.fact_values import cell_crypto, open_sealed
from tests.support.facts_seed import insert_fact

pytestmark = pytest.mark.anyio


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


class Reads:
    def __init__(self, page: uuid.UUID) -> None:
        self.page = page

    async def read_page_ids(self, conn: Any, case_id: uuid.UUID, person_id: uuid.UUID) -> set[uuid.UUID]:
        return {self.page}


async def test_citable_facts_opens_a_sealed_value_and_never_returns_it_empty(
    admin: psycopg.Connection, worker_db: Database, seed: Any
) -> None:
    _, case, page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="verified")
    await seal(worker_db, case)
    async with worker_db.job(case) as conn:
        [fact] = await citable_facts(conn, case, Reads(page), cell_crypto())  # type: ignore[arg-type]
        assert fact.value == NAMED
        with pytest.raises(CryptoError):
            await citable_facts(conn, case, Reads(page))  # type: ignore[arg-type]


async def test_before_the_migration_facts_are_written_and_read_plain(
    admin: psycopg.Connection, worker_db: Database, seed: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_yet(conn: Any) -> bool:
        return False

    monkeypatch.setattr(fact_values, "sealing_ready", not_yet)
    monkeypatch.setattr(repo, "sealing_ready", not_yet)
    _, case, page = a_page(admin, seed)
    fact = NewFact("zz_visit", {}, NAMED, ["w1", "w2"], {"x": 0.0}, dt.date(2020, 2, 3), "printed")
    async with worker_db.job(case) as conn:
        await repo.store_extraction(
            conn, case, page, source_type=None, facts=[fact], sealed=None, needs_human=False, reason=None,
            task="T-07b", model_id="zz-model", prompt_version="zz",
        )  # fmt: skip
        cur = await conn.execute(f"select {await fact_values.value_columns(conn)} from app.facts f")  # noqa: S608
        assert await cur.fetchall() == [(NAMED, None)]


async def test_the_job_seals_the_whole_case_batch_by_batch(
    admin: psycopg.Connection, worker_db: Database, seed: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.features.pipeline import fact_seal

    _, case, page = a_page(admin, seed)
    ids = [insert_fact(admin, case, page, "zz_visit", {}, f"Zz {n}", status="suggested") for n in range(3)]
    monkeypatch.setattr(fact_seal, "current", lambda: SimpleNamespace(crypto=cell_crypto()))
    monkeypatch.setattr(fact_seal, "BATCH", 2)
    monkeypatch.setattr(fact_seal.seal_batch, "__kwdefaults__", {"limit": 2})

    @asynccontextmanager
    async def transaction() -> AsyncIterator[Any]:
        async with worker_db.job(case) as conn:
            yield conn

    await fact_seal.seal_fact_values(SimpleNamespace(case_id=case, job_id=uuid.uuid4(), transaction=transaction))  # type: ignore[arg-type]
    assert [columns(admin, i)["value"] for i in ids] == [None, None, None]


async def test_a_page_read_again_carries_a_sealed_checked_fact_over(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, seed: Any
) -> None:
    from app.features.pipeline import service

    _, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, "zz cough", ["w1", "w2"], status="verified")
    await seal(worker_db, case)
    blob = columns(admin, fact)["sealed"]
    before = [("w1", "zz"), ("w2", "cough")]
    words = tuple(OcrWord(w, t, (0, 0, 1, 0, 1, 1, 0, 1), 0.9) for w, t in [("w3", "zz"), ("w4", "cough")])
    async with worker_db.job(case) as conn:
        await service._settle(conn, case, page, before, OcrPage(1, 10, 10, words), cell_crypto())
    moved = admin.execute("select word_ids, value, value_sealed from app.facts where id = %s", (fact,)).fetchone()
    assert moved == (["w3", "w4"], None, blob)
    logged = admin.execute(
        "select old_value, new_value, old_value_sealed, new_value_sealed from app.fact_verifications"
        " where fact_id = %s and action = 'remapped'",
        (fact,),
    ).fetchone()
    assert logged == (None, None, blob, blob)
    assert await open_sealed(admin_dsn, cell_crypto(), case, fact, None, blob) == "zz cough"


def test_every_caller_of_the_citable_facts_hands_over_the_case_key_service() -> None:
    """A caller that leaves it out would fail only once a value is sealed."""
    wanted = {"citable_facts": 4, "citation_problems": 4}
    short: list[str] = []
    for path in Path(__file__).resolve().parents[2].joinpath("app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in wanted and len(node.args) + len(node.keywords) < wanted[name]:
                short.append(f"{path.name}:{node.lineno}")
    assert not short


async def test_a_handwritten_figure_of_a_sealed_value_is_still_marked_unsure(
    admin: psycopg.Connection, worker_db: Database, seed: Any
) -> None:
    from app.features.reader import repo as reader_repo

    _, case, page = a_page(admin, seed)
    admin.execute("update app.ocr_words set handwritten = true where page_id = %s and word_id in ('w1', 'w2')", (page,))
    insert_fact(admin, case, page, "zz_visit", {}, "zz 42", ["w1", "w2"], status="suggested")
    async with worker_db.job(case) as conn:
        [before] = await reader_repo.page_facts(conn, case, page, cell_crypto())
    await seal(worker_db, case)
    async with worker_db.job(case) as conn:
        [after] = await reader_repo.page_facts(conn, case, page, cell_crypto())
    assert before["unsure_word_ids"] == after["unsure_word_ids"] == ["w2"]
    assert after["value"] == "zz 42"


async def test_the_backfill_leaves_a_fact_someone_holds_and_does_not_wait_for_it(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, seed: Any
) -> None:
    _, case, page = a_page(admin, seed)
    held, free = (insert_fact(admin, case, page, "zz_visit", {}, f"Zz {n}", status="suggested") for n in (1, 2))
    with psycopg.connect(admin_dsn) as holder:
        holder.execute("select 1 from app.facts where id = %s for update", (held,))
        try:
            assert await asyncio.wait_for(seal(worker_db, case), timeout=10) == 1
        finally:
            holder.rollback()
    assert (columns(admin, free)["value"], columns(admin, held)["value"]) == (None, "Zz 1")
    assert await seal(worker_db, case) == 1  # taken up the next time
