"""Rule 3 at the read log (ninth review 3.3, 7.4 (p) and (q)): `has_read` and `own_read_page_ids` hold only for a read
of the picture the page's current words came from. Ids only."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import psycopg
import pytest

from app.core.contracts.reading import PageReads
from app.core.db import Database
from app.features.reader.log import ReaderPageReadLog
from tests.support.db import scope_for
from tests.support.review_rows import add_read, new_page_version, new_picture, new_words
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@dataclass
class World:
    case: uuid.UUID
    expert: uuid.UUID
    assistant: uuid.UUID
    org: uuid.UUID
    page: uuid.UUID


@pytest.fixture
def w(seed: Seed) -> World:
    expert, assistant = seed.person(), seed.person()
    org = seed.org(kind="team", members={expert: "owner", assistant: "assistant"})
    case = seed.case(org, expert, members={assistant: "assistant"})
    return World(case, expert, assistant, org, seed.page(case, seed.document(case), 1))


@pytest.fixture(params=[PageReads(), ReaderPageReadLog()], ids=["core", "reader"])
def log(request: pytest.FixtureRequest) -> PageReads | ReaderPageReadLog:
    return request.param  # type: ignore[no-any-return]


async def opened(
    api_db: Database, log: PageReads | ReaderPageReadLog, w: World, person: uuid.UUID, case: uuid.UUID | None = None
) -> bool:
    """Whether the gate opens page 1, and that the list of all read pages says the same."""
    case = case or w.case
    async with api_db.request(scope_for(person)) as conn:
        one = await log.has_read(conn, case, 1, person)
        every = await log.own_read_page_ids(conn, case, person)
    assert every == ({w.page} if one else set())
    return one


async def test_a_read_of_the_picture_behind_the_words_opens_the_page(
    api_db: Database, admin: psycopg.Connection, w: World, log: PageReads
) -> None:
    version = new_page_version(admin, w.case, w.page)
    assert not await opened(api_db, log, w, w.expert)
    add_read(admin, w.case, w.page, w.expert, version)
    assert await opened(api_db, log, w, w.expert)
    assert not await opened(api_db, log, w, w.assistant), "another person's read opens nothing"
    add_read(admin, w.case, w.page, w.assistant, version)
    assert await opened(api_db, log, w, w.assistant), "the gate answers for the person asking"


async def test_new_words_on_the_same_picture_keep_it_open_and_a_new_picture_shuts_it(
    api_db: Database, admin: psycopg.Connection, w: World, log: PageReads
) -> None:
    add_read(admin, w.case, w.page, w.expert, new_page_version(admin, w.case, w.page))
    new_words(admin, w.case, w.page)
    assert await opened(api_db, log, w, w.expert)
    version = new_page_version(admin, w.case, w.page)
    assert not await opened(api_db, log, w, w.expert)
    add_read(admin, w.case, w.page, w.expert, version)
    assert await opened(api_db, log, w, w.expert)


async def test_a_page_with_no_current_words_is_shut(
    api_db: Database, admin: psycopg.Connection, w: World, log: PageReads
) -> None:
    add_read(admin, w.case, w.page, w.expert, None)
    assert not await opened(api_db, log, w, w.expert)
    add_read(admin, w.case, w.page, w.expert, new_picture(admin, w.case, w.page))
    assert not await opened(api_db, log, w, w.expert)
    new_words(admin, w.case, w.page)
    assert await opened(api_db, log, w, w.expert)


async def test_a_read_with_no_version_counts_only_while_the_picture_is_the_backfilled_one(
    api_db: Database, admin: psycopg.Connection, w: World, log: PageReads
) -> None:
    new_page_version(admin, w.case, w.page, legacy=True)
    add_read(admin, w.case, w.page, w.expert, None)
    assert await opened(api_db, log, w, w.expert)
    new_page_version(admin, w.case, w.page)
    assert not await opened(api_db, log, w, w.expert)


async def test_a_case_that_shares_the_bundle_opens_the_page_with_its_own_read_only(
    api_db: Database, admin: psycopg.Connection, seed: Seed, w: World, log: PageReads
) -> None:
    version = new_page_version(admin, w.case, w.page)  # held by the first case (0180)
    other = seed.case(w.org, w.expert)
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (w.case, other),
    )
    add_read(admin, w.case, w.page, w.expert, version)
    assert not await opened(api_db, log, w, w.expert, other)
    add_read(admin, other, w.page, w.expert, version)
    assert await opened(api_db, log, w, w.expert, other)


async def test_the_gate_tells_someone_with_no_access_nothing(
    api_db: Database, admin: psycopg.Connection, seed: Seed, w: World, log: PageReads
) -> None:
    add_read(admin, w.case, w.page, w.expert, new_page_version(admin, w.case, w.page))
    stranger = seed.person()
    seed.org(kind="personal", members={stranger: "owner"})
    async with api_db.request(scope_for(stranger)) as conn:
        assert await log.has_read(conn, w.case, 1, w.expert) is False
