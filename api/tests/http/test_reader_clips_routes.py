"""Slice B, screen S09: clips, a picture of part of a page kept for the report (decision 0040, migration 0235).

- `POST /v1/cases/{id}/pages/{n}/clips` `{region: {x0, y0, x1, y1}, label?}` (`page.read`): the server cuts the
  region out of the stored page (a 300 dpi render of the page PDF, else the page picture), as the page was shown
  (the viewer's turn applied), seals it, and keeps it. 201; 422 for a rectangle that is not inside the page or is
  smaller than 2% a side, or a name over 120 characters; 409 when the page has nothing to cut from.
- `GET /clips` (`case.view_content`): the case's clips, newest first, without pictures; removed ones only with
  `?include_removed=true`. `GET /clips/{id}/image`: the picture, never cached, also for a removed clip.
- `PATCH /clips/{id}` changes the name only; `DELETE /clips/{id}` hides it (idempotent), the picture stays.
- Clips are always on: nothing reads a flag. A clip is not a read: it records none and shows no suggestion.
- The name is sealed with the case key and never logged.
"""

from __future__ import annotations

import hashlib
import io
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from PIL import Image, ImageChops, ImageStat

from app.core.contracts.document_words import page_pdf_path
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.storage import CaseFileStorage, StorageError
from app.features.pipeline.paths import page_image_path
from tests.support.files import build_app, local_storage
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())
NAME = "Drug list from the surgery"
RED, GREEN, BLUE, YELLOW = (220, 20, 20), (20, 200, 20), (20, 20, 220), (230, 230, 20)
WHOLE = {"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0}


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
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
def world(seed: Seed) -> dict[str, Any]:
    expert, assistant, viewer, stranger, other = (seed.person() for _ in range(5))
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    elsewhere = seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    doc = seed.document(case)
    return {
        "case": case,
        "elsewhere": elsewhere,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "other": other,
        "doc": doc,
        "seed": seed,
    }


def base(w: dict[str, Any]) -> str:
    return f"/v1/cases/{w['case']}"


def quarters(width: int = 400, height: int = 600) -> Image.Image:
    """A page picture with four plain quarters: red and green above, blue and yellow below."""
    im = Image.new("RGB", (width, height))
    for box, colour in (
        ((0, 0, width // 2, height // 2), RED),
        ((width // 2, 0, width, height // 2), GREEN),
        ((0, height // 2, width // 2, height), BLUE),
        ((width // 2, height // 2, width, height), YELLOW),
    ):
        im.paste(colour, box)
    return im


def jpeg(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "JPEG", quality=95)
    return out.getvalue()


async def give_page(
    w: dict[str, Any],
    n: int,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    *,
    picture: Image.Image | None = None,
    image: Image.Image | None = None,
    as_pdf: bool = False,
    stored_rotation: int = 0,
    turn: int = 0,
) -> uuid.UUID:
    """A page with the four-quarter picture (or the same as a one-page PDF), stored sealed like the pipeline does."""
    seed: Seed = w["seed"]
    page = seed.page(w["case"], w["doc"], n)
    im = picture or quarters()
    path = page_image_path(w["case"], page)
    admin.execute("update app.pages set image_path = %s, rotation = %s where id = %s", (path, stored_rotation, page))
    await storage.put(path, await CRYPTO.encrypt(aconn, w["case"], jpeg(image or im), purpose=path))
    if as_pdf:
        pdf = io.BytesIO()
        im.save(pdf, "PDF", resolution=72.0)  # a page as many points as the picture has pixels
        pdf_path = page_pdf_path(w["case"], page)
        await storage.put(pdf_path, await CRYPTO.encrypt(aconn, w["case"], pdf.getvalue(), purpose=pdf_path))
    if turn:
        admin.execute(
            "insert into app.page_turns (page_id, degrees, person_id) values (%s, %s, %s)", (page, turn, w["expert"])
        )
    return page


async def clip(
    client: httpx.AsyncClient, w: dict[str, Any], n: int, region: dict[str, float], **body: Any
) -> httpx.Response:
    return await client.post(f"{base(w)}/pages/{n}/clips", json={"region": region, **body})


def box(x0: float, y0: float, x1: float, y1: float) -> dict[str, float]:
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def picture_of(response: httpx.Response) -> Image.Image:
    assert response.status_code == 200, response.text
    return Image.open(io.BytesIO(response.content)).convert("RGB")


def same_picture(got: Image.Image, expected: Image.Image, tolerance: float = 10.0) -> bool:
    """The same area within a small difference (JPEG, resampling): mean error per channel under `tolerance`."""
    shape_ok = abs(got.width / got.height - expected.width / expected.height) < 0.03
    diff = ImageChops.difference(got, expected.resize(got.size))
    return shape_ok and max(ImageStat.Stat(diff).mean) < tolerance


async def test_the_expert_and_an_assistant_make_a_clip(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    for who in ("expert", "assistant"):
        client = await client_for(world[who])
        made = await clip(client, world, 12, box(0.0, 0.0, 0.5, 0.5), label=NAME)
        assert made.status_code == 201, made.text
        assert made.headers["cache-control"] == "private, no-store"
        body = made.json()
        assert set(body) == {
            "id",
            "page_no",
            "region",
            "rotation",
            "label",
            "width_px",
            "height_px",
            "sha256",
            "created_by",
            "created_at",
            "removed_at",
        }
        assert body["page_no"] == 12 and body["label"] == NAME and body["removed_at"] is None
        assert body["region"] == box(0.0, 0.0, 0.5, 0.5) and body["created_by"] == str(world[who])
        assert body["width_px"] > 0 and body["height_px"] > 0 and len(body["sha256"]) == 64


async def test_who_may_clip_and_who_may_look(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    made = (await clip(await client_for(world["expert"]), world, 12, box(0, 0, 0.5, 0.5))).json()
    one = f"{base(world)}/clips/{made['id']}"

    viewer = await client_for(world["viewer"])
    assert (await clip(viewer, world, 12, box(0, 0, 0.5, 0.5))).status_code == 403
    assert (await viewer.patch(one, json={"label": "x"})).status_code == 403
    assert (await viewer.delete(one)).status_code == 403
    assert (await viewer.get(f"{base(world)}/clips")).status_code == 200  # may look, not make
    assert (await viewer.get(f"{one}/image")).status_code == 200

    stranger = await client_for(world["stranger"])
    assert (await clip(stranger, world, 12, box(0, 0, 0.5, 0.5))).status_code == 404
    for call in (stranger.get(f"{base(world)}/clips"), stranger.get(f"{one}/image")):
        assert (await call).status_code == 404
    assert (await stranger.patch(one, json={"label": "x"})).status_code == 404
    assert (await stranger.delete(one)).status_code == 404

    no_csrf = await client_for(world["expert"], csrf=False)
    assert (await clip(no_csrf, world, 12, box(0, 0, 0.5, 0.5))).status_code == 403
    assert (await no_csrf.delete(one)).status_code == 403


async def test_clips_work_with_no_flag_row_and_with_a_flag_row_set_off(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    seed = world["seed"]
    seed.case_member(world["case"], world["other"], "assistant", added_by=world["expert"])
    seed.flag("clips", "person", world["assistant"], enabled=False)
    seed.flag("clips", "person", world["other"], enabled=False)
    for who in ("expert", "assistant", "other"):  # expert: no flag row; the others: a row with enabled=false
        c = await client_for(world[who])
        made = await clip(c, world, 12, box(0, 0, 0.5, 0.5))
        assert made.status_code == 201
        one = f"{base(world)}/clips/{made.json()['id']}"
        assert (await c.get(f"{base(world)}/clips")).status_code == 200
        assert (await c.get(f"{one}/image")).status_code == 200
        assert (await c.patch(one, json={"label": "x"})).status_code == 200
        assert (await c.delete(one)).status_code == 204


@pytest.mark.parametrize(
    "region",
    [
        box(0.5, 0.0, 0.5, 0.5),  # no width
        box(0.6, 0.0, 0.4, 0.5),  # backwards
        box(0.0, 0.5, 0.5, 0.2),
        box(-0.1, 0.0, 0.5, 0.5),  # off the page
        box(0.0, 0.0, 1.2, 0.5),
        box(0.0, 0.0, 0.01, 0.5),  # under 2% a side
        box(0.0, 0.0, 0.5, 0.019),
        {"x0": 0.0, "y0": 0.0, "x1": 0.5},  # a side missing
        {"x0": "left", "y0": 0.0, "x1": 0.5, "y1": 0.5},
    ],
)
async def test_a_rectangle_that_is_not_on_the_page_is_refused(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    region: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    assert (await clip(client, world, 12, region)).status_code == 422
    assert (await client.get(f"{base(world)}/clips")).json()["clips"] == []


async def test_a_clip_is_whole_pages_or_the_smallest_allowed(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    assert (await clip(client, world, 12, WHOLE)).status_code == 201
    assert (await clip(client, world, 12, box(0.1, 0.1, 0.12, 0.12))).status_code == 201
    assert (await clip(client, world, 12, box(0, 0, 0.5, 0.5), label="x" * 121)).status_code == 422
    assert (await clip(client, world, 12, box(0, 0, 0.5, 0.5), label="x" * 120)).status_code == 201


async def test_the_picture_is_the_chosen_region_of_the_page(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    for region, expected_box in (
        (box(0.0, 0.0, 0.5, 0.5), (0, 0, 200, 300)),  # the red quarter
        (box(0.5, 0.5, 1.0, 1.0), (200, 300, 400, 600)),  # the yellow one
        (box(0.25, 0.25, 0.75, 0.75), (100, 150, 300, 450)),  # where all four meet
    ):
        made = (await clip(client, world, 12, region)).json()
        shown = await client.get(f"{base(world)}/clips/{made['id']}/image")
        assert shown.headers["content-type"] == "image/jpeg"
        assert shown.headers["cache-control"] == "private, no-store"
        got = picture_of(shown)
        assert same_picture(got, quarters().crop(expected_box))
        assert (got.width, got.height) == (made["width_px"], made["height_px"])
        assert hashlib.sha256(shown.content).hexdigest() == made["sha256"]


async def test_a_turned_page_is_cut_as_the_expert_saw_it(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin, turn=90)
    client = await client_for(world["expert"])
    seen = quarters().rotate(-90, expand=True)  # a quarter turn clockwise, 600 wide and 400 high
    for region, expected_box in (
        (box(0.0, 0.0, 0.5, 0.5), (0, 0, 300, 200)),
        (box(0.5, 0.0, 1.0, 1.0), (300, 0, 600, 400)),
    ):
        made = (await clip(client, world, 12, region)).json()
        assert made["rotation"] == 90
        assert same_picture(
            picture_of(await client.get(f"{base(world)}/clips/{made['id']}/image")), seen.crop(expected_box)
        )


async def test_the_page_pdf_is_cut_again_at_print_sharpness(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin, as_pdf=True)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0.5, 0.0, 1.0, 0.5))).json()
    got = picture_of(await client.get(f"{base(world)}/clips/{made['id']}/image"))
    assert same_picture(got, quarters().crop((200, 0, 400, 300)))
    assert got.width > 600  # 300 dpi of a 200 point wide area is about 830 pixels; the 150 dpi picture has 100 to 400


async def test_a_pdf_page_stored_turned_and_turned_again_is_cut_as_shown(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    # The scan came in sideways: the pipeline stored it 90 turned (`pages.rotation`) and the picture is made that
    # way; the expert then turned it a quarter more. What they saw is the PDF turned half a turn.
    await give_page(
        world,
        12,
        storage,
        aconn,
        admin,
        as_pdf=True,
        stored_rotation=90,
        turn=90,
        image=quarters().rotate(-90, expand=True),  # the picture the pipeline made from the PDF
    )
    client = await client_for(world["expert"])
    seen = quarters().rotate(-180, expand=True)
    made = (await clip(client, world, 12, box(0.0, 0.0, 0.5, 0.5))).json()
    got = picture_of(await client.get(f"{base(world)}/clips/{made['id']}/image"))
    assert same_picture(got, seen.crop((0, 0, 200, 300)))


async def test_a_long_side_is_held_to_3600_pixels(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin, picture=Image.new("RGB", (4800, 1200), RED))
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, WHOLE)).json()
    assert made["width_px"] == 3600 and made["height_px"] == 900


async def test_a_page_with_nothing_to_cut_from_is_a_conflict_and_leaves_nothing(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    world["seed"].page(world["case"], world["doc"], 5)  # no picture and no PDF
    client = await client_for(world["expert"])
    refused = await clip(client, world, 5, box(0, 0, 0.5, 0.5))
    assert refused.status_code == 409
    assert (await clip(client, world, 999, box(0, 0, 0.5, 0.5))).status_code == 404
    assert (await client.get(f"{base(world)}/clips")).json()["clips"] == []


async def test_no_clip_row_without_its_picture(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])

    async def broken(path: str, data: bytes) -> None:
        raise StorageError("the store is down")

    monkeypatch.setattr(storage, "put", broken)
    refused = await clip(client, world, 12, box(0, 0, 0.5, 0.5))
    assert refused.status_code == 503
    assert admin.execute("select count(*) from app.clips where case_id = %s", (world["case"],)).fetchone() == (0,)


async def test_clips_list_newest_first_without_pictures_and_removed_ones_only_on_request(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 3, storage, aconn, admin)
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    first = (await clip(client, world, 3, box(0, 0, 0.5, 0.5), label="First")).json()
    second = (await clip(client, world, 12, box(0.5, 0, 1, 0.5))).json()
    listed = await client.get(f"{base(world)}/clips")
    assert listed.status_code == 200 and listed.headers["cache-control"] == "private, no-store"
    rows = listed.json()["clips"]
    assert [r["id"] for r in rows] == [second["id"], first["id"]]
    assert rows[0]["label"] == "" and rows[1]["label"] == "First" and rows[1]["page_no"] == 3
    assert all("image" not in r and "bytes" not in r for r in rows)

    assert (await client.delete(f"{base(world)}/clips/{second['id']}")).status_code == 204
    assert [r["id"] for r in (await client.get(f"{base(world)}/clips")).json()["clips"]] == [first["id"]]
    everything = (await client.get(f"{base(world)}/clips?include_removed=true")).json()["clips"]
    assert [r["id"] for r in everything] == [second["id"], first["id"]]
    assert everything[0]["removed_at"] is not None and everything[1]["removed_at"] is None


async def test_removing_hides_the_clip_but_its_picture_is_still_served_and_a_second_remove_is_quiet(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0, 0, 0.5, 0.5))).json()
    one = f"{base(world)}/clips/{made['id']}"
    before = (await client.get(f"{one}/image")).content
    assert (await client.delete(one)).status_code == 204
    stamp = admin.execute("select removed_at from app.clips where id = %s", (made["id"],)).fetchone()
    assert stamp and stamp[0] is not None
    assert (await client.delete(one)).status_code == 204  # nothing more to do
    assert admin.execute("select removed_at from app.clips where id = %s", (made["id"],)).fetchone() == stamp
    assert (await client.get(f"{one}/image")).content == before  # a figure already placed still needs it
    assert (await client.delete(f"{base(world)}/clips/{uuid.uuid4()}")).status_code == 404


async def test_only_the_name_changes(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0, 0, 0.5, 0.5), label="Before")).json()
    one = f"{base(world)}/clips/{made['id']}"
    renamed = await client.patch(one, json={"label": NAME})
    assert renamed.status_code == 200 and renamed.json()["label"] == NAME
    assert renamed.json() | {"label": None} == made | {"label": None}  # the rest is exactly as it was
    assert (await client.patch(one, json={"label": ""})).json()["label"] == ""
    assert (await client.patch(one, json={"label": "x" * 121})).status_code == 422
    for other in ({"region": box(0, 0, 1, 1)}, {"label": "x", "page_no": 3}, {"sha256": "0" * 64}, {}):
        assert (await client.patch(one, json=other)).status_code == 422, other
    assert (await client.patch(f"{base(world)}/clips/{uuid.uuid4()}", json={"label": "x"})).status_code == 404


async def test_the_name_is_sealed_and_the_picture_too(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0, 0, 0.5, 0.5), label=NAME)).json()
    sealed, path, sha = admin.execute(
        "select label, image_path, sha256 from app.clips where id = %s", (made["id"],)
    ).fetchone()  # type: ignore[misc]
    assert sealed is not None and NAME.encode() not in bytes(sealed)
    assert path == f"cases/{world['case']}/clips/{made['id']}.jpg"
    stored = await storage.get(path)
    assert not stored.startswith(b"\xff\xd8")  # not a plain JPEG at rest
    assert (
        hashlib.sha256(
            await CRYPTO.open_with(await CRYPTO.key(aconn, world["case"]), world["case"], stored, purpose=path)
        ).hexdigest()
        == sha
    )
    await client.patch(f"{base(world)}/clips/{made['id']}", json={"label": "Another name"})
    (again,) = admin.execute("select label from app.clips where id = %s", (made["id"],)).fetchone()  # type: ignore[misc]
    assert b"Another name" not in bytes(again)


async def test_another_cases_clip_is_not_found_here(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    seed: Seed,
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    made = (await clip(await client_for(world["expert"]), world, 12, box(0, 0, 0.5, 0.5))).json()
    stranger = await client_for(world["stranger"])
    own = f"/v1/cases/{world['elsewhere']}"
    assert (await stranger.get(f"{own}/clips")).json()["clips"] == []
    assert (await stranger.get(f"{own}/clips/{made['id']}/image")).status_code == 404
    assert (await stranger.patch(f"{own}/clips/{made['id']}", json={"label": "x"})).status_code == 404
    assert (await stranger.delete(f"{own}/clips/{made['id']}")).status_code == 404
    assert admin.execute("select removed_at, label from app.clips where id = %s", (made["id"],)).fetchone() == (
        None,
        None,
    )


async def test_clipping_is_not_reading(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    assert (await clip(client, world, 12, box(0, 0, 0.5, 0.5))).status_code == 201
    assert admin.execute("select count(*) from app.page_reads where person_id = %s", (world["expert"],)).fetchone() == (
        0,
    )
    facts = await client.get(f"{base(world)}/pages/12/facts")
    assert facts.status_code == 423 and facts.json()["error"]["code"] == "blind_read"


async def test_the_name_and_the_picture_never_reach_the_logs(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    with caplog.at_level(logging.DEBUG):
        made = (await clip(client, world, 12, box(0, 0, 0.5, 0.5), label=NAME)).json()
        await client.patch(f"{base(world)}/clips/{made['id']}", json={"label": NAME + " 2"})
        await client.get(f"{base(world)}/clips")
        await client.delete(f"{base(world)}/clips/{made['id']}")
    assert "Drug list" not in caplog.text


@pytest.mark.parametrize("as_pdf", [False, True])
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
async def test_the_clip_is_cut_in_the_turn_the_box_was_drawn_in_not_the_one_stored_for_the_page(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    turn: int,
    as_pdf: bool,
) -> None:
    # The shared page turn (one row for everyone on the case) is a different one from what the expert was looking at,
    # e.g. an assistant turned the page meanwhile, or the expert's own save of the turn had not landed.
    await give_page(world, 12, storage, aconn, admin, as_pdf=as_pdf, turn=(turn + 90) % 360)
    client = await client_for(world["expert"])
    seen = quarters().rotate(-turn, expand=True)  # clockwise by `turn`, computed on its own
    for region, expected_box in (
        (box(0.0, 0.0, 0.5, 0.5), (0, 0, seen.width // 2, seen.height // 2)),
        (box(0.5, 0.5, 1.0, 1.0), (seen.width // 2, seen.height // 2, seen.width, seen.height)),
    ):
        made = (await clip(client, world, 12, region, turn=turn)).json()
        assert made["rotation"] == turn
        got = picture_of(await client.get(f"{base(world)}/clips/{made['id']}/image"))
        assert same_picture(got, seen.crop(expected_box))


async def test_a_clip_without_a_turn_is_cut_in_the_stored_page_turn_as_before(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    await give_page(world, 12, storage, aconn, admin, turn=180)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0.0, 0.0, 0.5, 0.5))).json()
    assert made["rotation"] == 180
    got = picture_of(await client.get(f"{base(world)}/clips/{made['id']}/image"))
    assert same_picture(got, quarters().rotate(180).crop((0, 0, 200, 300)))


@pytest.mark.parametrize("bad", [45, 360, -90, 91, "90", None, 90.5])
async def test_a_turn_that_is_not_a_quarter_turn_is_refused(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
    bad: Any,
) -> None:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    refused = await clip(client, world, 12, box(0, 0, 0.5, 0.5), turn=bad)
    if bad is None:  # `null` is the same as leaving it out
        assert refused.status_code == 201
    else:
        assert refused.status_code == 422, refused.text
    assert len((await client.get(f"{base(world)}/clips")).json()["clips"]) == (1 if bad is None else 0)


async def _made_clip(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> tuple[Any, dict[str, Any], str]:
    await give_page(world, 12, storage, aconn, admin)
    client = await client_for(world["expert"])
    made = (await clip(client, world, 12, box(0, 0, 0.5, 0.5))).json()
    return client, made, f"cases/{world['case']}/clips/{made['id']}.jpg"


async def test_a_picture_that_is_not_the_one_kept_is_not_served(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    client, made, path = await _made_clip(client_for, storage, aconn, admin, world)
    other = jpeg(Image.new("RGB", (50, 50), BLUE))  # sealed correctly, but not the picture that was cut
    await storage.put(path, await CRYPTO.encrypt(aconn, world["case"], other, purpose=path))
    shown = await client.get(f"{base(world)}/clips/{made['id']}/image")
    assert shown.status_code == 404 and shown.json()["error"]["code"] == "not_found"
    assert not shown.content.startswith(b"\xff\xd8")


async def test_a_picture_that_cannot_be_opened_is_not_found_not_a_server_error(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    client, made, path = await _made_clip(client_for, storage, aconn, admin, world)
    await storage.put(path, b"not a sealed picture")
    shown = await client.get(f"{base(world)}/clips/{made['id']}/image")
    assert shown.status_code == 404 and shown.json()["error"]["code"] == "not_found"


async def test_a_case_with_no_key_gives_not_found_not_a_server_error(
    client_for: Any,
    storage: CaseFileStorage,
    aconn: psycopg.AsyncConnection,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    client, made, _ = await _made_clip(client_for, storage, aconn, admin, world)
    admin.execute("delete from app.case_keys where case_id = %s", (world["case"],))
    CRYPTO.forget(world["case"])
    shown = await client.get(f"{base(world)}/clips/{made['id']}/image")
    assert shown.status_code == 404 and shown.json()["error"]["code"] == "not_found"
