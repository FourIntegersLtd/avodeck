"""Slice B: a page read before the upgrade that is owed again (ninth review 2.5 and 4.1). Such a read names no picture,
so it ends no obligation: with `FOCUS_OBLIGATIONS` on, the page says it is not read to the named expert, who can then
read it again. Everyone else's answer, and everything with the flag off, is as before. Made-up pages."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts import focus
from app.core.contracts.review_obligations import open_obligations
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import page_image_path
from app.features.reader import repo, transcript
from tests.support.db import scope_for
from tests.support.files import build_app, local_storage
from tests.support.page_versions import backfilled
from tests.support.review_rows import add_read, owe
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())
PICTURE = b"\xff\xd8\xff synthetic picture"


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], storage: CaseFileStorage) -> FastAPI:
    return build_app(api_db, auth_env, storage=storage, crypto=CRYPTO)


@pytest.fixture(autouse=True)
def flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")


@pytest.fixture
async def world(seed: Seed, admin: psycopg.Connection, admin_dsn: str, storage: CaseFileStorage) -> dict[str, Any]:
    """A case from before the upgrade: one page with its backfilled picture, read by the expert and a colleague."""
    expert, colleague = seed.person(), seed.person()
    org = seed.org(kind="team", members={expert: "owner", colleague: "expert"})
    case = seed.case(org, expert, status="active", members={colleague: "co_expert"})
    page = seed.page(case, seed.document(case), 1)
    path = page_image_path(case, page)
    admin.execute("update app.pages set image_path = %s where id = %s", (path, page))
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        await storage.put(path, await CRYPTO.encrypt(conn, case, PICTURE, purpose=path))
    backfilled(admin, [page])
    row = admin.execute("select id from app.page_source_versions where page_id = %s", (page,)).fetchone()
    assert row is not None
    for person in (expert, colleague):
        add_read(admin, case, page, person, None)
    return {"case": case, "expert": expert, "colleague": colleague, "page": page, "version": row[0]}


def url(w: dict[str, Any], what: str = "") -> str:
    return f"/v1/cases/{w['case']}/pages/1{what}"


async def says_read(client: Any, w: dict[str, Any]) -> bool:
    got = await client.get(url(w))
    assert got.status_code == 200
    return bool(got.json()["read"])


async def still_open(api_db: Database, w: dict[str, Any]) -> int:
    async with api_db.request(scope_for(w["expert"])) as conn:
        return len(await open_obligations(conn, w["case"]))


async def test_an_old_read_of_an_owed_page_is_not_read_and_reading_it_again_ends_it(
    client_for: Any, api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    owe(admin, world["case"], world["page"], world["version"])
    client = await client_for(world["expert"])
    assert await says_read(client, world) is False
    await client.get(url(world, "/image"))
    body = {"dwell_seconds": 30, "source_version_id": str(world["version"])}
    got = await client.post(url(world, "/read"), json=body)
    assert got.status_code == 200 and got.json()["read"] is True
    assert await says_read(client, world) is True
    assert await still_open(api_db, world) == 0


async def test_an_old_read_with_nothing_owed_still_counts(client_for: Any, world: dict[str, Any]) -> None:
    assert await says_read(await client_for(world["expert"]), world) is True


async def test_a_colleagues_answer_does_not_change(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    owe(admin, world["case"], world["page"], world["version"])
    assert await says_read(await client_for(world["colleague"]), world) is True


async def test_with_the_flag_off_the_old_read_still_counts(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FOCUS_OBLIGATIONS")
    owe(admin, world["case"], world["page"], world["version"])
    assert await says_read(await client_for(world["expert"]), world) is True


def becomes_named_expert(admin: psycopg.Connection, w: dict[str, Any], person: Any) -> None:
    admin.execute("update app.cases set named_expert_id = %s where id = %s", (person, w["case"]))


async def test_a_read_made_before_becoming_the_named_expert_is_made_again(
    client_for: Any, api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """A colleague's read names the picture but never counts for citing, so it ends nothing when they take over."""
    owe(admin, world["case"], world["page"], world["version"])
    add_read(admin, world["case"], world["page"], world["colleague"], world["version"])
    client = await client_for(world["colleague"])
    assert await says_read(client, world) is True
    becomes_named_expert(admin, world, world["colleague"])
    assert await says_read(client, world) is False
    async with api_db.request(scope_for(world["colleague"])) as conn:
        args = (conn, world["case"], world["page"], world["colleague"], 30)
        assert await repo.record_read_once(*args, via="entry", version=world["version"]) is True
        assert await repo.record_read_once(*args, via="entry", version=world["version"]) is False
    assert await says_read(client, world) is True
    assert await still_open(api_db, {**world, "expert": world["colleague"]}) == 0


@pytest.mark.parametrize("owed", [True, False])
async def test_an_entry_of_an_owed_page_is_not_read_until_its_picture_is_shown(
    client_for: Any,
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    owed: bool,
) -> None:
    async def on(*args: Any) -> bool:
        return True

    monkeypatch.setattr(focus, "on_for_case", on)
    if owed:
        owe(admin, world["case"], world["page"], world["version"])
    client = await client_for(world["expert"])
    read_entry = f"/v1/cases/{world['case']}/entries/{world['page']}/read"
    got = await client.post(read_entry, json={"dwell_seconds": 30})
    assert got.status_code == (409 if owed else 200)
    await client.get(url(world, "/image"))
    got = await client.post(read_entry, json={"dwell_seconds": 30})
    assert got.status_code == 200
    assert await still_open(api_db, world) == 0


async def test_an_owed_page_is_read_again_in_the_transcript_once_its_picture_is_shown(
    client_for: Any,
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ready(*args: Any) -> bool:
        return True

    monkeypatch.setattr(transcript, "entries_ready", ready)
    owe(admin, world["case"], world["page"], world["version"])

    async def view() -> list[int]:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await transcript.record_seen(conn, world["case"], world["expert"], page_no=1, picture_opened=True)

    assert await view() == []  # the picture itself was never sent, so nothing new is recorded
    await (await client_for(world["expert"])).get(url(world, "/image"))
    assert await view() == [1]
    assert await still_open(api_db, world) == 0
    assert await view() == []
