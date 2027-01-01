"""Flag `verify_at_cite`: who is offered a suggested finding, with slice B's real read log (not the stand-in).

- A co-expert who has read the page is offered the finding the named expert's reading unlocked (rule 3: their own
  read, not the named expert's).
- The cost of that check does not grow with the number of offered pages: one query, not one per page.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts.reading import PageReads
from app.core.db import Database
from tests.fixtures.write.world import PLAN, Reads, World, app_for, build
from tests.support.contracts import add_fact
from tests.support.db import ClientFor
from tests.support.fact_values import seal_case
from tests.support.packs import LAUNCH
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    app = app_for(api_db, auth_env, LAUNCH, Reads())
    app.state.page_reads = PageReads()  # the real read log
    return app


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> World:
    w = build(seed, admin, LAUNCH, Reads())
    seed.flag("verify_at_cite", "person", w.co_expert)
    read(admin, w, w.read_page, w.expert, citing=True)
    return w


def read(admin: psycopg.Connection, w: World, page: uuid.UUID, person: uuid.UUID, *, citing: bool) -> None:
    version_page(admin, w.case, page, legacy=True)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, counts_for_citing)"
        " values (%s, %s, %s, 20, %s)",
        (w.case, page, person, citing),
    )


async def queries_for_workspace(client: Any, w: World) -> tuple[list[str], int]:
    got = await client.get(w.url(f"questions/{w.question}/workspace"))
    assert got.status_code == 200, got.text
    match = re.search(r"queries=(\d+)", got.headers["server-timing"])
    assert match
    return [s["fact_id"] for s in got.json()["suggested"]], int(match.group(1))


async def test_a_co_expert_who_has_read_the_page_is_offered_the_suggested_finding(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    read(admin, world, world.read_page, world.co_expert, citing=False)
    offered, _ = await queries_for_workspace(await client_for(world.co_expert), world)
    assert offered == [str(world.suggested)]


async def test_the_number_of_queries_does_not_grow_with_the_number_of_offered_pages(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    read(admin, world, world.read_page, world.co_expert, citing=False)
    client = await client_for(world.co_expert)
    one, queries_one = await queries_for_workspace(client, world)
    assert len(one) == 1
    for n in range(3, 8):
        page = seed.page(world.case, world.document, n)
        add_fact(admin, world.case, page, status="suggested", value=PLAN)
        read(admin, world, page, world.expert, citing=True)
        read(admin, world, page, world.co_expert, citing=False)
    many, queries_many = await queries_for_workspace(client, world)
    assert len(many) == 6
    assert queries_many == queries_one


async def test_a_suggested_finding_with_a_sealed_value_is_offered_with_it(
    client_for: ClientFor, world: World, admin: psycopg.Connection, app: FastAPI, worker_dsn: str
) -> None:
    read(admin, world, world.read_page, world.co_expert, citing=False)
    client = await client_for(world.co_expert)
    before = (await client.get(world.url(f"questions/{world.question}/workspace"))).json()["suggested"]
    await seal_case(worker_dsn, app.state.crypto, world.case)
    after = (await client.get(world.url(f"questions/{world.question}/workspace"))).json()["suggested"]
    assert after == before and after[0]["value"] == PLAN
