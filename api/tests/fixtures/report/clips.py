"""Clips for slice F's tests (decision 0040): real small JPEGs, a clip row as slice B leaves it (the picture sealed
under the case key at `cases/<case>/clips/<id>.jpg`, its hash in the row) and ways to spoil the stored picture.

The pictures are plain colour blocks; nothing here looks like a record.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from typing import Any

import psycopg
from PIL import Image
from psycopg import AsyncConnection

from app.core.storage import CaseFileStorage
from tests.fixtures.report.world import CRYPTO, World
from tests.support.packs import Combo

RED = (200, 30, 30)
BLUE = (30, 30, 200)


def jpeg(width: int = 300, height: int = 150, colour: tuple[int, int, int] = RED) -> bytes:
    """A small real JPEG: a colour block with a darker band, so two pictures never share bytes by accident."""
    image = Image.new("RGB", (width, height), colour)
    for x in range(width // 4, width // 2):
        for y in range(height // 4, height // 2):
            image.putpixel((x, y), (255 - colour[0], 255 - colour[1], 255 - colour[2]))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=90)
    return out.getvalue()


def figure_words(combo: Combo) -> dict[str, str]:
    """How the combination's jurisdiction pack words a figure (`report.yaml`, `figure_wording`), read as written."""
    return dict(combo.raw("jurisdiction", "report.yaml")["figure_wording"])


def fill(template: str, **values: object) -> str:
    """The wording's <word> places filled in one pass (the same rule the report uses)."""
    return re.sub(r"<([a-z]+)>", lambda m: str(values[m.group(1)]), template)


def caption(combo: Combo, n: int, page: int, text: str | None = None) -> str:
    """The line a figure prints under its picture, built from the pack's own wording, never written in a test."""
    words = figure_words(combo)
    label = fill(words["figure_caption"], n=n, caption=text) if text else fill(words["figure"], n=n)
    return fill(words["figure_page"], label=label, page=page)


def is_caption(combo: Combo, line: str) -> bool:
    return line.startswith(figure_words(combo)["figure"].split("<n>")[0])


def image_path(case: uuid.UUID, clip: uuid.UUID) -> str:
    return f"cases/{case}/clips/{clip}.jpg"


async def add_clip(
    admin: psycopg.Connection,
    aconn: AsyncConnection,
    storage: CaseFileStorage,
    w: World,
    *,
    page: int = 0,
    picture: bytes | None = None,
    store: bool = True,
    removed: bool = False,
    case: uuid.UUID | None = None,
    page_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """A clip of the case's page `page` (0-based into `w.pages`), picture sealed and stored unless `store` is false."""
    owner = case or w.case
    data = picture if picture is not None else jpeg()
    clip = uuid.uuid4()
    path = image_path(owner, clip)
    shape = Image.open(io.BytesIO(data))
    admin.execute(
        "insert into app.clips (id, case_id, page_id, region, image_path, sha256, width_px, height_px, created_by,"
        " removed_at) values (%s, %s, %s, array[0.1, 0.1, 0.6, 0.4], %s, %s, %s, %s, %s, %s)",
        (
            clip,
            owner,
            page_id or w.pages[page],
            path,
            hashlib.sha256(data).hexdigest(),
            shape.width,
            shape.height,
            w.expert,
            "2026-01-01" if removed else None,
        ),
    )
    if store:
        await storage.put(path, await CRYPTO.encrypt(aconn, owner, data, purpose=path))
    return clip


async def spoil(
    storage: CaseFileStorage, aconn: AsyncConnection, w: World, clip: uuid.UUID, picture: bytes | None
) -> None:
    """Replace the stored picture with other bytes (still sealed, so it opens) or, with None, take it away."""
    path = image_path(w.case, clip)
    if picture is None:
        await storage.delete([path])
    else:
        await storage.put(path, await CRYPTO.encrypt(aconn, w.case, picture, purpose=path))


def figure_line(n: int) -> str:
    return f"[[clip:{n}]]"


def ref(clip: uuid.UUID, caption: str | None = None) -> dict[str, Any]:
    return {"clip_id": str(clip), **({"caption": caption} if caption else {})}
