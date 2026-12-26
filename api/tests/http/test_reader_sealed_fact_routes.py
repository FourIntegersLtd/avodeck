"""Slice B: checking facts whose value is sealed (and ones not yet sealed) keeps working, and the check log
never holds a sealed fact's value in plain text. Values are the launch stub facts."""

# ruff: noqa: F811 (the fixtures of the checking tests are imported and then named as arguments)

from __future__ import annotations

import asyncio
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from tests.http.test_reader_verify_routes import (  # noqa: F401
    CRYPTO,
    aconn,
    act,
    app,
    base,
    clearer_copy,
    facts,
    read,
    world,
)
from tests.support.fact_values import open_sealed, seal_case
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_a_sealed_value_reads_and_checks_like_a_plain_one(
    admin: psycopg.Connection, admin_dsn: str, worker_dsn: str, world: dict[str, Any]
) -> None:
    from app.features.pipeline.fact_seal import seal_batch

    client = world["client"]
    await read(client, world)
    plain = await facts(client, world)
    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.job(world["case"]) as conn:
            assert await seal_batch(conn, CRYPTO, world["case"], limit=1) == 1  # one sealed, the rest plain
    finally:
        await database.close()
    assert [f["value"] for f in await facts(client, world)] == [f["value"] for f in plain]
    sealed_id = admin.execute(
        "select id from app.facts where page_id = %s and value_sealed is not null", (world["page_id"],)
    ).fetchone()[0]  # type: ignore[index]
    fact = next(f for f in await facts(client, world) if f["id"] == str(sealed_id))

    checked = await act(client, world, fact, action="correct")
    assert checked.status_code == 200, checked.text
    assert checked.json()["value"] == fact["value"]
    edited = await act(client, world, checked.json(), action="edit", new_value=fact["value"].upper())
    assert edited.status_code == 200, edited.text
    assert edited.json()["value"] == fact["value"].upper()

    stored = admin.execute("select value, value_sealed from app.facts where id = %s", (sealed_id,)).fetchone()
    assert stored is not None and stored[0] is None
    rows = admin.execute(
        "select old_value, new_value, old_value_sealed, new_value_sealed from app.fact_verifications"
        " where fact_id = %s order by seq",
        (sealed_id,),
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(None, None), (None, None)]
    case = world["case"]
    last = await open_sealed(admin_dsn, CRYPTO, case, sealed_id, None, rows[-1][3])
    assert last == fact["value"].upper()
    assert await open_sealed(admin_dsn, CRYPTO, case, sealed_id, None, rows[-1][2]) == fact["value"]
    assert admin.execute("select app.fact_verifications_chain_ok(%s)", (case,)).fetchone() == (True,)


async def test_a_check_made_while_the_backfill_is_sealing_logs_no_plain_value(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, Any]
) -> None:
    from app.features.pipeline.fact_seal import seal_batch

    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.job(world["case"]) as conn:  # sealed, and not yet committed
            await seal_batch(conn, CRYPTO, world["case"])
            check = asyncio.create_task(act(client, world, fact, action="not_right"))
            await asyncio.sleep(1)
    finally:
        await database.close()
    response = await check
    assert response.status_code == 200, response.text
    logged = admin.execute(
        "select old_value, new_value from app.fact_verifications where fact_id = %s", (fact["id"],)
    ).fetchall()
    assert logged == [(None, None)]


async def test_an_undone_check_and_a_move_show_a_sealed_value(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, worker_dsn: str, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    plain = (await facts(client, world))[0]
    await seal_case(worker_dsn, CRYPTO, world["case"])
    fact = (await facts(client, world))[0]
    checked = await act(client, world, fact, action="correct")
    assert checked.status_code == 200, checked.text
    undone = await act(client, world, checked.json(), "undo")
    assert undone.status_code == 200, undone.text
    assert undone.json()["value"] == plain["value"]
    await clearer_copy(seed, admin, aconn, world, 901)
    await read(client, world, 901)
    moved = await act(client, world, undone.json(), "move", to_page_no=901, word_ids=undone.json()["word_ids"])
    assert moved.status_code == 200, moved.text
    assert moved.json()["value"] == plain["value"]
