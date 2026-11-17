"""The clips contract slice F reads through (`app.core.contracts.clips`, decision 0040, migration 0614).

- `known_clips` says which of the given ids are clips of this case, removed ones included; another case's clip or an
  id that is nothing is simply not in the answer.
- `clip_image` gives a clip's picture, opened from the sealed store and checked against the stored hash; a picture that
  is missing, cannot be opened or no longer matches its hash raises `ClipUnavailable` (it never returns other bytes).
- Both work for the API (as the person, under row-level security) and for the case's own worker job, which has no
  grant on the clips table: `app.clip_rows` answers for the job's case only.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.contracts.clips import ClipUnavailable, clip_image, known_clips
from app.core.db import Database
from app.core.storage import CaseFileStorage
from tests.fixtures.report.clips import BLUE, add_clip, jpeg, spoil
from tests.fixtures.report.world import CRYPTO, Reads, World, build
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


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
def world(seed: Seed, admin: psycopg.Connection) -> World:
    return build(seed, admin, LAUNCH, Reads())


async def test_known_clips_are_this_cases_own_removed_ones_included(
    api_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    mine = await add_clip(admin, aconn, storage, world)
    gone = await add_clip(admin, aconn, storage, world, page=1, removed=True)
    elsewhere = seed.case(world.org, world.expert, status="active", packs=world.combo.case_row())
    page = seed.page(elsewhere, seed.document(elsewhere), 1)
    theirs = await add_clip(admin, aconn, storage, world, case=elsewhere, page_id=page, store=False)
    nothing = uuid.uuid4()
    async with api_db.request(scope_for(world.expert)) as conn:
        found = await known_clips(conn, world.case, [mine, gone, theirs, nothing])
        assert found == {mine, gone}
        assert await known_clips(conn, world.case, []) == set()
    async with api_db.request(scope_for(world.outsider)) as conn:
        assert await known_clips(conn, world.case, [mine]) == set(), "someone with no access to the case sees none"


async def test_a_clips_picture_is_opened_and_checked_against_its_hash(
    api_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    picture = jpeg(400, 200)
    clip = await add_clip(admin, aconn, storage, world, picture=picture, page=1)
    async with api_db.request(scope_for(world.expert)) as conn:
        image = await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)
    assert image.jpeg == picture
    assert image.sha256 == hashlib.sha256(picture).hexdigest()
    assert (image.width_px, image.height_px) == (400, 200)
    assert image.page_no == 2, "the page's bundle number, not its position"


async def test_a_removed_clips_picture_is_still_there(
    api_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    clip = await add_clip(admin, aconn, storage, world, removed=True)
    async with api_db.request(scope_for(world.expert)) as conn:
        assert (await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)).jpeg


async def test_the_worker_reads_a_picture_for_its_own_case_only(
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    clip = await add_clip(admin, aconn, storage, world)
    other = seed.case(world.org, world.expert, status="active", packs=world.combo.case_row())
    async with worker_db.job(world.case) as conn:
        assert (await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)).jpeg
    async with worker_db.job(other) as conn:
        with pytest.raises(ClipUnavailable):
            await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)
        with pytest.raises(ClipUnavailable):
            await clip_image(conn, other, clip, storage=storage, crypto=CRYPTO)


async def test_the_worker_still_cannot_read_the_clips_table(worker_dsn: str, world: World) -> None:
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(world.case),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("select count(*) from app.clips")


async def test_an_api_session_cannot_pose_as_a_job_to_read_another_cases_clip(
    api_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    clip = await add_clip(admin, aconn, storage, world)
    stranger = seed.person()
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    async with api_db.request(scope_for(stranger)) as conn:
        await conn.execute("select set_config('app.job_case_id', %s, true)", (str(world.case),))
        assert await known_clips(conn, world.case, [clip]) == set()
        with pytest.raises(ClipUnavailable):
            await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)


async def test_a_picture_that_is_missing_changed_or_not_ours_is_unavailable(
    api_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    missing = await add_clip(admin, aconn, storage, world, store=False)
    changed = await add_clip(admin, aconn, storage, world)
    await spoil(storage, aconn, world, changed, jpeg(300, 150, BLUE))  # sealed and opens, but not the hashed bytes
    unsealed = await add_clip(admin, aconn, storage, world)
    await storage.put(f"cases/{world.case}/clips/{unsealed}.jpg", b"not sealed under the case key")
    async with api_db.request(scope_for(world.expert)) as conn:
        for clip in (missing, changed, unsealed, uuid.uuid4()):
            with pytest.raises(ClipUnavailable):
                await clip_image(conn, world.case, clip, storage=storage, crypto=CRYPTO)
