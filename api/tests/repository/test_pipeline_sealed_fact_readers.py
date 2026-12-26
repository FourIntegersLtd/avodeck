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
from app.core.contracts.document_words import word_purpose
from app.core.contracts.facts import citable_facts
from app.core.crypto import CryptoError
from app.core.db import Database
from app.core.packs import default_library
from app.features.pipeline import repo
from app.features.pipeline.repo import NewFact
from tests.repository.test_pipeline_fact_values_sealed import NAMED, a_page, columns, seal
from tests.support.db import scope_for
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


async def test_a_new_reading_of_the_words_flags_a_sealed_checked_value_they_no_longer_show(
    admin: psycopg.Connection, worker_db: Database, api_db: Database, seed: Any
) -> None:
    from app.features.reader import repo as reader_repo

    expert, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, "zz cough", ["w1", "w2"], status="verified")
    async with worker_db.job(case) as conn:
        for word, text in [("w1", "zz"), ("w2", "sneeze"), *((f"w{n}", "x") for n in range(3, 10))]:
            sealed = await cell_crypto().encrypt(conn, case, text.encode(), purpose=word_purpose(page, word))
            admin.execute(
                "update app.ocr_words set text = %s where page_id = %s and word_id = %s", (sealed, page, word)
            )
    await seal(worker_db, case)
    async with api_db.request(scope_for(expert)) as conn:
        await reader_repo.flag_unsupported(conn, cell_crypto(), case, page, ["w2"], expert, except_fact=uuid.uuid4())
    flagged = admin.execute("select flagged_for from app.fact_flags where fact_id = %s", (fact,)).fetchall()
    assert flagged == [("recheck",)]


async def test_the_timeline_facts_open_a_sealed_value(
    admin: psycopg.Connection, worker_db: Database, api_db: Database, seed: Any
) -> None:
    from app.features.understand import repo as timeline
    from app.features.understand import services

    expert, case, page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="verified")
    await seal(worker_db, case)
    services.configure(
        services.UnderstandServices(kit=None, crypto=cell_crypto(), embedder=None, packs=default_library())
    )
    state = SimpleNamespace(packs=default_library())
    request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())
    try:
        async with api_db.request(scope_for(expert)) as conn:
            seen = await timeline.visible_facts(request, conn, case)  # type: ignore[arg-type]
    finally:
        services.configure(None)
    assert [f.value for f in seen] == [NAMED]


async def test_a_value_that_does_not_open_back_to_itself_stays_plain_and_fails_the_job(
    admin: psycopg.Connection, worker_db: Database, seed: Any, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    from app.features.pipeline import fact_seal

    _, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="suggested")
    before = columns(admin, fact)

    async def wrong(*args: Any, **kwargs: Any) -> str:
        return "zz something else"

    monkeypatch.setattr(fact_seal, "open_value", wrong)
    monkeypatch.setattr(fact_seal, "current", lambda: SimpleNamespace(crypto=cell_crypto()))

    @asynccontextmanager
    async def transaction() -> AsyncIterator[Any]:
        async with worker_db.job(case) as conn:
            yield conn

    ctx = SimpleNamespace(case_id=case, job_id=uuid.uuid4(), transaction=transaction)
    with pytest.raises(fact_seal.SealProofFailed):
        await fact_seal.seal_fact_values(ctx)  # type: ignore[arg-type]
    assert columns(admin, fact) == before
    assert str(fact) in caplog.text and "Canary" not in caplog.text


async def test_the_command_reports_a_case_whose_last_sealing_failed_and_exits_non_zero(
    admin: psycopg.Connection, worker_db: Database, seed: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.features.pipeline import seal_values_cli

    _, case, page = a_page(admin, seed)
    insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="suggested")
    admin.execute("insert into app.jobs (case_id, kind, priority) values (%s, 'seal_fact_values', 0)", (case,))
    for status in ("running", "failed"):
        admin.execute("update app.jobs set status = %s where case_id = %s", (status, case))
    problems: list[uuid.UUID] = []
    assert case in await seal_values_cli.queue(worker_db, [case], problems=problems)
    assert problems == [case]

    async def one_problem(case_ids: list[uuid.UUID] | None) -> tuple[int, int]:
        return 1, 1

    monkeypatch.setattr(seal_values_cli, "_run", one_problem)
    assert await asyncio.to_thread(seal_values_cli.main, []) == 1


def test_0242_gives_up_rather_than_queueing_everyone_and_validates_on_its_own() -> None:
    folder = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
    adds = (folder / "0242_reader_fact_value_sealed.sql").read_text()
    assert "set lock_timeout = '3s';" in adds and "reset lock_timeout;" in adds
    assert "validate constraint" not in adds
    validates = (folder / "0243_reader_fact_value_once_validated.sql").read_text()
    assert "validate constraint facts_value_once" in validates


async def test_a_reassignment_during_the_backfill_waits_for_it_and_logs_no_plain_value(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, seed: Any
) -> None:
    _, case, page = a_page(admin, seed)
    other = seed.person()
    facts = [
        insert_fact(admin, case, page, "zz_visit", {}, NAMED, status=status) for status in ("verified", "rejected")
    ]

    def reassign() -> None:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute("set lock_timeout = '10s'")
            conn.execute("update app.cases set named_expert_id = %s where id = %s", (other, case))

    async with worker_db.job(case) as conn:  # sealed, and not yet committed
        from app.features.pipeline.fact_seal import seal_batch

        assert await seal_batch(conn, cell_crypto(), case) == 2
        moving = asyncio.create_task(asyncio.to_thread(reassign))
        await asyncio.sleep(1)
    await moving
    for fact in facts:
        assert columns(admin, fact)["value"] is None and columns(admin, fact)["sealed"] is not None
    logged = admin.execute(
        "select old_value, new_value from app.fact_verifications where case_id = %s and action = 'reset'", (case,)
    ).fetchall()
    assert logged == [(None, None), (None, None)]


async def test_holding_a_fact_for_a_check_lets_another_expert_step_flag_it(
    admin: psycopg.Connection, admin_dsn: str, worker_db: Database, api_db: Database, seed: Any
) -> None:
    """Two corrections of overlapping words each hold their own fact and flag the other's: the flag's foreign key
    must not wait for the hold, or they deadlock."""
    from app.features.reader import repo as reader_repo

    expert, case, page = a_page(admin, seed)
    fact = insert_fact(admin, case, page, "zz_visit", {}, NAMED, status="verified")
    async with api_db.request(scope_for(expert)) as conn:
        await reader_repo.hold_facts(conn, [fact])
        with psycopg.connect(admin_dsn, autocommit=True) as other:
            other.execute("set lock_timeout = '2s'")
            other.execute(
                "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'recheck', %s)",
                (case, fact, expert),
            )
