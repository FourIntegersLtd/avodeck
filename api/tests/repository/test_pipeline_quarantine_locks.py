"""Setting a page aside, and putting it back, lock in the order the reader's fact actions do: the page row first,
then its facts, then the audit trail. In another order the two can each hold what the other waits for, and the
database ends one of them with an error."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest

from app.core.crypto import CaseCrypto, LocalKeyProvider
from tests.fixtures.stub_facts import load_stub_facts
from tests.support.db import ClientFor
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
CRYPTO = CaseCrypto(LocalKeyProvider.generate())
AUDIT_LOCK = 7410001  # one writer of the audit trail at a time, held until commit (0004)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def world(seed: Seed, aconn: psycopg.AsyncConnection, client_for: ClientFor) -> dict[str, Any]:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    loaded = await load_stub_facts(aconn, case, pages=[118], crypto=CRYPTO)
    # One checked fact, so that putting the page back has a fact to change.
    await aconn.execute(
        "update app.facts set status = 'verified' where id = (select id from app.facts where page_id = %s limit 1)",
        (loaded[118].page_id,),
    )
    return {"case": case, "page": loaded[118].page_id, "client": await client_for(expert)}


async def quarantine(client: httpx.AsyncClient, w: dict[str, Any]) -> httpx.Response:
    return await client.post(f"/v1/cases/{w['case']}/pages/{w['page']}/quarantine", json={"reason": "other_name"})


async def release(client: httpx.AsyncClient, w: dict[str, Any]) -> httpx.Response:
    return await client.delete(f"/v1/cases/{w['case']}/pages/{w['page']}/quarantine")


async def while_a_fact_action_holds_the_page(
    admin_dsn: str, page_id: uuid.UUID, call: Any
) -> tuple[bool, bool, bool, httpx.Response]:
    """Holds the page as Undo does, starts `call`, and looks at what it holds while it waits."""
    async with await psycopg.AsyncConnection.connect(admin_dsn) as holder:
        await holder.execute("select 1 from app.pages where id = %s for share", (page_id,))
        running = asyncio.create_task(call)
        waited = await queued_behind_a_lock(running, admin_dsn)
        cur = await holder.execute("select pg_try_advisory_xact_lock(%s)", (AUDIT_LOCK,))
        audit_free = bool((await cur.fetchone() or [False])[0])
        try:
            async with holder.transaction():
                await holder.execute("select 1 from app.facts where page_id = %s for update nowait", (page_id,))
            facts_free = True
        except psycopg.errors.LockNotAvailable:
            facts_free = False
    return waited, audit_free, facts_free, await asyncio.wait_for(running, 10)


async def test_setting_a_page_aside_takes_the_page_before_the_audit_trail(
    admin_dsn: str, world: dict[str, Any]
) -> None:
    waited, audit_free, facts_free, done = await while_a_fact_action_holds_the_page(
        admin_dsn, world["page"], quarantine(world["client"], world)
    )
    assert waited, "it did not wait for the page"
    assert audit_free, "it holds the audit trail while it waits for the page"
    assert facts_free
    assert done.status_code == 200 and done.json()["status"] == "confirmed"


async def test_putting_a_page_back_takes_the_page_before_its_facts(admin_dsn: str, world: dict[str, Any]) -> None:
    assert (await quarantine(world["client"], world)).status_code == 200
    waited, audit_free, facts_free, done = await while_a_fact_action_holds_the_page(
        admin_dsn, world["page"], release(world["client"], world)
    )
    assert waited, "it did not wait for the page"
    assert audit_free
    assert facts_free, "it holds the page's facts while it waits for the page"
    assert done.status_code == 200 and done.json()["status"] == "undone"
