"""Slice B, P1b: version-bound reads (ninth review 3.1, 3.2 and 7.4 rows (m) and (n)).

- `GET .../pages/{n}/image` writes a receipt for the page's current source version before it answers; without a
  receipt there is no picture (503). Its `ETag` and `X-Avodeck-Page-Version` name the current version. A thumbnail
  writes none.
- `POST .../pages/{n}/read` `{dwell_seconds, source_version_id}`: 422 without the version or with another page's,
  409 `not_shown` for one never sent to the caller, 200 `page_changed` true when it has been superseded.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import page_image_path, thumbnail_path
from app.features.reader import repo
from tests.support.files import build_app, local_storage
from tests.support.page_versions import version_page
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


@pytest.fixture
async def world(seed: Seed, admin: psycopg.Connection, admin_dsn: str, storage: CaseFileStorage) -> dict[str, Any]:
    expert, assistant = seed.person(), seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    doc = seed.document(case)
    pages = {n: seed.page(case, doc, n) for n in (1, 2)}
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        for page in pages.values():
            path = page_image_path(case, page)
            admin.execute("update app.pages set image_path = %s where id = %s", (path, page))
            await storage.put(path, await CRYPTO.encrypt(conn, case, PICTURE, purpose=path))
    versions = {n: version_page(admin, case, page) for n, page in pages.items()}
    return {"case": case, "expert": expert, "assistant": assistant, "pages": pages, "versions": versions}


def url(w: dict[str, Any], n: int, what: str) -> str:
    return f"/v1/cases/{w['case']}/pages/{n}/{what}"


def receipts(admin: psycopg.Connection, page: uuid.UUID) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select person_id, source_version_id, case_id from app.page_pictures_served where page_id = %s"
        " order by first_served_at",
        (page,),
    ).fetchall()


def reads(admin: psycopg.Connection, page: uuid.UUID) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select person_id, source_version_id from app.page_reads where page_id = %s order by seq", (page,)
    ).fetchall()


def supersede(admin: psycopg.Connection, w: dict[str, Any], n: int) -> uuid.UUID:
    admin.execute("update app.page_source_versions set superseded_at = now() where id = %s", (w["versions"][n],))
    row = admin.execute(
        "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz:new') returning id",
        (w["case"], w["pages"][n]),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def read(client: httpx.AsyncClient, w: dict[str, Any], n: int, version: object) -> httpx.Response:
    return await client.post(url(w, n, "read"), json={"dwell_seconds": 30, "source_version_id": str(version)})


async def test_the_picture_writes_a_receipt_and_names_the_current_version(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    got = await client.get(url(world, 1, "image"))
    version = world["versions"][1]
    assert got.status_code == 200 and got.content == PICTURE
    assert got.headers["etag"] == f'"{version}"'
    assert got.headers["x-avodeck-page-version"] == str(version)
    assert receipts(admin, world["pages"][1]) == [(world["expert"], version, world["case"])]


async def test_a_new_picture_is_named_and_gets_its_own_receipt(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 1, "image"))
    new = supersede(admin, world, 1)
    got = await client.get(url(world, 1, "image"))
    assert got.headers["x-avodeck-page-version"] == str(new)
    assert [r[1] for r in receipts(admin, world["pages"][1])] == [world["versions"][1], new]


async def test_no_receipt_no_picture(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(repo, "record_served", broken)
    got = await (await client_for(world["expert"])).get(url(world, 1, "image"))
    assert got.status_code == 503
    assert b"synthetic picture" not in got.content and "x-avodeck-page-version" not in got.headers


async def test_a_page_with_no_version_sends_no_picture(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    for table in ("page_text_versions", "page_source_versions"):
        admin.execute(f"delete from app.{table} where page_id = %s", (world["pages"][1],))
    got = await (await client_for(world["expert"])).get(url(world, 1, "image"))
    assert got.status_code == 503 and b"synthetic picture" not in got.content


async def test_a_thumbnail_writes_no_receipt(
    client_for: Any, admin: psycopg.Connection, admin_dsn: str, world: dict[str, Any], storage: CaseFileStorage
) -> None:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        path = thumbnail_path(world["case"], world["pages"][1])
        await storage.put(path, await CRYPTO.encrypt(conn, world["case"], PICTURE, purpose=path))
    got = await (await client_for(world["expert"])).get(url(world, 1, "image"), params={"size": "small"})
    assert got.status_code == 200
    assert receipts(admin, world["pages"][1]) == []


async def test_two_people_shown_the_same_page_have_a_receipt_each(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    for person in (world["expert"], world["assistant"]):
        assert (await (await client_for(person)).get(url(world, 1, "image"))).status_code == 200
    assert {r[0] for r in receipts(admin, world["pages"][1])} == {world["expert"], world["assistant"]}


async def test_a_read_without_a_version_is_refused(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 1, "image"))
    got = await client.post(url(world, 1, "read"), json={"dwell_seconds": 30})
    assert got.status_code == 422
    assert reads(admin, world["pages"][1]) == []


async def test_a_read_of_another_pages_version_is_refused(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 2, "image"))
    got = await read(client, world, 1, world["versions"][2])
    assert got.status_code == 422
    assert (await read(client, world, 1, uuid.uuid4())).status_code == 422
    assert reads(admin, world["pages"][1]) == []


async def test_a_version_never_sent_to_the_caller_cannot_be_read(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    await (await client_for(world["assistant"])).get(url(world, 1, "image"))  # another person's receipt
    got = await read(await client_for(world["expert"]), world, 1, world["versions"][1])
    assert got.status_code == 409 and got.json()["error"]["code"] == "not_shown"
    assert reads(admin, world["pages"][1]) == []


async def test_a_read_of_the_current_version_is_stored_with_it(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 1, "image"))
    got = await read(client, world, 1, world["versions"][1])
    assert got.status_code == 200 and got.json()["read"] is True and got.json()["page_changed"] is False
    assert reads(admin, world["pages"][1]) == [(world["expert"], world["versions"][1])]


async def test_a_read_of_a_superseded_version_is_kept_and_says_the_page_changed(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 1, "image"))
    new = supersede(admin, world, 1)
    got = await read(client, world, 1, world["versions"][1])
    assert got.status_code == 200 and got.json()["page_changed"] is True
    assert reads(admin, world["pages"][1]) == [(world["expert"], world["versions"][1])]
    assert new not in {r[1] for r in reads(admin, world["pages"][1])}  # nothing reads the current picture


async def test_a_transcription_records_the_picture_the_expert_was_sent(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.get(url(world, 1, "image"))
    for n in (1, 2):
        typed = await client.put(url(world, n, "transcription"), json={"text": "zz typed words"})
        assert typed.status_code == 202
    assert reads(admin, world["pages"][1]) == [(world["expert"], world["versions"][1])]
    assert reads(admin, world["pages"][2]) == [(world["expert"], None)]  # never sent: not a read of the picture
