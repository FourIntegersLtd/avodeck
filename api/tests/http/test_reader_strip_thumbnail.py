"""Slice B, screen S09: the page strip is served the small picture the pipeline already stored.

- `GET /v1/cases/{id}/pages/{n}/image?size=small` reads one object from storage, the page's stored thumbnail (tens
  of KB), never the full page picture (hundreds of KB): counted here in objects and bytes.
- What the strip shows is unchanged: the same page, as a JPEG, streamed and never cached. Nothing is noted as seen
  (rule 3): only the full picture counts as the page having been sent.
- With no stored thumbnail the small copy is still made from the full picture. A thumbnail that does not open is
  refused, exactly as a full picture that does not open is: it is never quietly replaced.
"""

from __future__ import annotations

import io
import random
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from PIL import Image, ImageChops, ImageDraw, ImageStat

from app.core.crypto import CaseCrypto, CiphertextInvalid, LocalKeyProvider
from app.core.db import Database
from app.core.storage import CaseFileStorage, StorageError
from app.features.pipeline.paths import page_image_path, thumbnail_path
from app.features.pipeline.render import Pictures, encode
from tests.support.files import build_app, local_storage
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())


def scan() -> Pictures:
    """An A4 page at 150 dpi (made-up letters and scanner noise), drawn and encoded by the pipeline's own code."""
    rng = random.Random(1)
    page = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(page)
    for y in range(80, 1680, 22):
        words = ("".join(rng.choices("abcdefghijklmnop", k=rng.randint(2, 9))) for _ in range(20))
        draw.text((90, y), " ".join(words), fill=(20, 20, 20), font_size=16)
    draw.rectangle((800, 1300, 1150, 1650), fill=(30, 60, 140))  # so a page shown turned or swapped would differ
    noise = Image.effect_noise(page.size, 60).convert("RGB")
    return encode(Image.blend(page, noise, 0.15))


class Watched:
    """Counts what is fetched: the path and the sealed size of each object."""

    def __init__(self, inner: CaseFileStorage) -> None:
        self.inner = inner
        self.got: list[tuple[str, int]] = []

    async def get(self, path: str) -> bytes:
        self.got.append((path, 0))  # asked for, even if it is not there
        data = await self.inner.get(path)
        self.got[-1] = (path, len(data))
        return data

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[Watched]:
    store = await local_storage(auth_env)
    try:
        yield Watched(store)
    finally:
        await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], storage: Any) -> FastAPI:
    return build_app(api_db, auth_env, storage=storage, crypto=CRYPTO)


@pytest.fixture
async def world(seed: Seed, admin: psycopg.Connection, admin_dsn: str, storage: Watched) -> dict[str, Any]:
    """A case with one page, its picture and thumbnail sealed and stored as the pipeline stores them."""
    expert, stranger = seed.person(), seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    page = seed.page(case, seed.document(case), 1)
    image, thumb = page_image_path(case, page), thumbnail_path(case, page)
    admin.execute("update app.pages set image_path = %s where id = %s", (image, page))
    version_page(admin, case, page)
    pictures = scan()
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        for path, data in ((image, pictures.image), (thumb, pictures.thumbnail)):
            await storage.put(path, await CRYPTO.encrypt(conn, case, data, purpose=path))
    return {
        "case": case,
        "page": page,
        "expert": expert,
        "stranger": stranger,
        "image": image,
        "thumb": thumb,
        "pictures": pictures,
    }


async def fetch(client: httpx.AsyncClient, w: dict[str, Any], size: str) -> httpx.Response:
    return await client.get(f"/v1/cases/{w['case']}/pages/1/image", params={"size": size})


def assert_shows_the_page(response: httpx.Response, w: dict[str, Any]) -> None:
    """A small JPEG of this page, the right way up, and never cached."""
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-type"] == "image/jpeg"
    small = Image.open(io.BytesIO(response.content))
    assert small.format == "JPEG" and 200 <= small.width <= 240
    page = Image.open(io.BytesIO(w["pictures"].image)).resize(small.size, Image.Resampling.BICUBIC)
    off = ImageStat.Stat(ImageChops.difference(small.convert("RGB"), page.convert("RGB"))).mean
    assert max(off) < 6, f"mean difference per channel {off}"


async def test_the_strip_picture_reads_only_the_stored_thumbnail(
    client_for: Any, storage: Watched, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    storage.got.clear()
    small = await fetch(client, world, "small")
    assert_shows_the_page(small, world)
    assert [path for path, _ in storage.got] == [world["thumb"]], "one object: the thumbnail the pipeline wrote"
    fetched = sum(size for _, size in storage.got)
    assert fetched < len(world["pictures"].image) / 20
    assert small.content == world["pictures"].thumbnail

    storage.got.clear()
    full = await fetch(client, world, "page")
    assert full.content == world["pictures"].image
    assert [path for path, _ in storage.got] == [world["image"]]


async def test_the_strip_picture_is_never_noted_as_the_page_having_been_sent(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def on(*_: Any) -> bool:
        return True

    # only where the route asks for it: noting the full picture need not depend on focused review being on
    monkeypatch.setattr("app.features.reader.router.on_for_case", on, raising=False)

    def noted() -> Any:
        found = admin.execute("select count(*) from app.page_pictures_served where page_id = %s", (world["page"],))
        return found.fetchone()

    client = await client_for(world["expert"])
    assert (await fetch(client, world, "small")).status_code == 200
    assert noted() == (0,)
    assert (await fetch(client, world, "page")).status_code == 200
    assert noted() == (1,), "control: the full picture is noted"


async def test_without_a_stored_thumbnail_the_small_copy_is_made_from_the_page_picture(
    client_for: Any, storage: Watched, world: dict[str, Any]
) -> None:
    await storage.delete([world["thumb"]])
    client = await client_for(world["expert"])
    storage.got.clear()
    assert_shows_the_page(await fetch(client, world, "small"), world)
    assert storage.got[-1][0] == world["image"]

    await storage.delete([world["image"]])
    assert (await fetch(client, world, "small")).status_code == 404


async def test_when_storage_fails_the_full_picture_is_not_asked_for_as_well(
    client_for: Any, storage: Watched, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An outage or a throttle is not a missing thumbnail: one read, then the page picture is not available (404)."""
    asked: list[str] = []

    async def refuse(path: str) -> bytes:
        asked.append(path)
        raise StorageError("storage: SlowDown")

    client = await client_for(world["expert"])
    monkeypatch.setattr(storage, "get", refuse)
    assert (await fetch(client, world, "small")).status_code == 404
    assert asked == [world["thumb"]]


async def test_a_page_with_no_picture_and_a_person_without_access_get_404_with_nothing_read(
    client_for: Any, admin: psycopg.Connection, storage: Watched, world: dict[str, Any]
) -> None:
    storage.got.clear()
    assert (await fetch(await client_for(world["stranger"]), world, "small")).status_code == 404
    admin.execute("update app.pages set image_path = null where id = %s", (world["page"],))  # a thumbnail is left over
    assert (await fetch(await client_for(world["expert"]), world, "small")).status_code == 404
    assert storage.got == []


@pytest.mark.parametrize("swapped", [False, True], ids=["altered", "another file of the case"])
async def test_a_thumbnail_that_does_not_open_is_refused_not_quietly_replaced(
    client_for: Any, storage: Watched, world: dict[str, Any], swapped: bool
) -> None:
    """The same outcome as a full picture that was altered or swapped (each file opens only under its own path)."""
    sealed = await storage.get(world["image" if swapped else "thumb"])
    await storage.put(world["thumb"], sealed if swapped else sealed[:-1] + bytes([sealed[-1] ^ 1]))
    client = await client_for(world["expert"])
    with pytest.raises(CiphertextInvalid):
        await fetch(client, world, "small")
