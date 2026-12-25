# ruff: noqa: F811  (pytest fixtures imported from the world module)
"""Slice G's items on Today cost one statement each, however many cases the expert has.

New pages are looked for on every case together; only a case that has some is asked which of them the expert has
read. What each item says is unchanged, and a case the person is not the named expert of still gives nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard
from app.core.db import Database, RequestScope, statement_count
from app.features.after_serving import today
from tests.fixtures.test_after_serving_world import (  # noqa: F401
    Reads,
    World,
    aconn,
    app,
    combo,
    mailer,
    make_version,
    model,
    ocr,
    reads,
    services,
    storage,
    world,
)
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("app")]


def cards(*cases: uuid.UUID) -> list[CaseCard]:
    """Only the ids matter to these providers."""
    return [CaseCard.model_construct(case_id=c) for c in cases]


async def ask(database: Database, person: uuid.UUID, provider: Any, *cases: uuid.UUID) -> tuple[list[Any], int]:
    """The provider's items as this person sees them, and how many statements it sent."""
    async with database.request(RequestScope(person, (), "r")) as conn:
        counter = [0]
        token = statement_count.set(counter)
        try:
            return await provider(conn, cards(*cases)), counter[0]
        finally:
            statement_count.reset(token)


def more_cases(seed: Seed, w: World, n: int) -> list[uuid.UUID]:
    made = [seed.case(w.org, w.expert, status="active") for _ in range(n)]
    for case in made:  # pages of their own, but nothing served
        seed.page(case, seed.document(case), 1)
    return made


@pytest.mark.parametrize("provider", [today.written_questions_due, today.new_pages, today.opposing_to_check])
async def test_each_item_is_one_statement_however_many_cases(
    api_db: Database, seed: Seed, world: World, provider: Any
) -> None:
    assert await ask(api_db, world.expert, provider, world.case) == ([], 1)
    assert await ask(api_db, world.expert, provider, world.case, *more_cases(seed, world, 5)) == ([], 1)
    assert await ask(api_db, world.expert, provider) == ([], 0)


async def test_new_pages_are_counted_per_served_case_and_only_after_serving(
    api_db: Database, admin: psycopg.Connection, aconn: AsyncConnection, seed: Seed, world: World, reads: Reads
) -> None:
    before = seed.page(world.case, seed.document(world.case), 7)
    admin.execute("update app.pages set created_at = now() - interval '1 day' where id = %s", (before,))
    await make_version(admin, aconn, world)
    others = more_cases(seed, world, 2)
    document = seed.document(world.case)
    new = [seed.page(world.case, document, n) for n in (8, 9)]
    admin.execute(  # a page not numbered yet
        "insert into app.pages (bundle_id, document_id) select bundle_id, document_id from app.pages where id = %s",
        (new[1],),
    )

    items, statements = await ask(api_db, world.expert, today.new_pages, world.case, *others)
    assert [(i.case_id, i.count) for i in items] == [(world.case, 2)]
    assert statements <= 2  # the pages, then the reads of the one case that has some

    reads.rows.add((world.case, new[0], 8, world.expert))
    reads.rows.add((world.case, new[1], 9, world.co_expert))  # someone else's reading does not count
    items, _ = await ask(api_db, world.expert, today.new_pages, world.case, *others)
    assert [(i.case_id, i.count) for i in items] == [(world.case, 1)]

    for person in (world.co_expert, world.assistant, world.viewer, world.outsider):
        assert (await ask(api_db, person, today.new_pages, world.case, *others))[0] == []
