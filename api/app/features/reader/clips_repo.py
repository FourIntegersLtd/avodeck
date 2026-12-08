"""SQL for `clips` (migration 0235, decision 0040). Names are sealed with the case key and never logged."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg import AsyncConnection

from app.core.crypto import CaseCrypto
from app.features.reader.clips_schemas import ClipOut, Region

_COLUMNS = (
    "c.id, p.bundle_page_no as page_no, c.region, c.rotation, c.label, c.width_px, c.height_px, c.sha256,"
    " c.created_by, c.created_at, c.removed_at"
)


def clips_path(case_id: uuid.UUID, clip_id: uuid.UUID) -> str:
    """Where a clip's sealed picture is kept: under the case's prefix, so deleting the case removes it."""
    return f"cases/{case_id}/clips/{clip_id}.jpg"


def label_purpose(clip_id: uuid.UUID) -> str:
    return f"clips/{clip_id}/label"


async def source(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> dict[str, Any] | None:
    """What a clip of the page is cut from: the page id, its picture, its stored rotation and the viewer's turn."""
    cur = await conn.execute(
        "select p.id, p.image_path, p.rotation, coalesce(t.degrees, 0) as turn"
        " from app.pages p join app.cases c on c.bundle_id = p.bundle_id"
        " left join app.page_turns t on t.page_id = p.id"
        " where c.id = %s and p.bundle_page_no = %s and not p.quarantined",
        (case_id, page_no),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return {"id": row[0], "image_path": row[1], "rotation": row[2], "turn": row[3]}


def _out(row: tuple[Any, ...], label: str) -> ClipOut:
    x0, y0, x1, y1 = (round(float(v), 6) for v in row[2])
    return ClipOut(
        id=row[0],
        page_no=row[1],
        region=Region(x0=x0, y0=y0, x1=x1, y1=y1),
        rotation=row[3],
        label=label,
        width_px=row[5],
        height_px=row[6],
        sha256=row[7],
        created_by=row[8],
        created_at=row[9],
        removed_at=row[10],
    )


async def _unsealed(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, rows: list[tuple[Any, ...]]
) -> list[ClipOut]:
    key = await crypto.key(conn, case_id) if any(r[4] is not None for r in rows) else b""
    out = []
    for row in rows:
        label = ""
        if row[4] is not None:
            label = (await crypto.open_with(key, case_id, bytes(row[4]), purpose=label_purpose(row[0]))).decode()
        out.append(_out(row, label))
    return out


async def add(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    *,
    clip_id: uuid.UUID,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    region: Region,
    rotation: int,
    label: str,
    sha256: str,
    width_px: int,
    height_px: int,
    person_id: uuid.UUID,
) -> ClipOut:
    sealed = await crypto.encrypt(conn, case_id, label.encode(), purpose=label_purpose(clip_id)) if label else None
    await conn.execute(
        "insert into app.clips (id, case_id, page_id, region, rotation, label, image_path, sha256, width_px,"
        " height_px, created_by) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            clip_id,
            case_id,
            page_id,
            [region.x0, region.y0, region.x1, region.y1],
            rotation,
            sealed,
            clips_path(case_id, clip_id),
            sha256,
            width_px,
            height_px,
            person_id,
        ),
    )
    found = await one(conn, crypto, case_id, clip_id)
    assert found is not None  # just inserted, and the maker may see it
    return found


async def one(conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, clip_id: uuid.UUID) -> ClipOut | None:
    cur = await conn.execute(
        f"select {_COLUMNS} from app.clips c join app.pages p on p.id = c.page_id"  # noqa: S608 (fixed fragment)
        " where c.case_id = %s and c.id = %s",
        (case_id, clip_id),
    )
    row = await cur.fetchone()
    return (await _unsealed(conn, crypto, case_id, [row]))[0] if row else None


async def listing(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, *, include_removed: bool
) -> list[ClipOut]:
    cur = await conn.execute(
        f"select {_COLUMNS} from app.clips c join app.pages p on p.id = c.page_id"  # noqa: S608 (fixed fragment)
        " where c.case_id = %s and (%s or c.removed_at is null) order by c.created_at desc, c.id desc",
        (case_id, include_removed),
    )
    return await _unsealed(conn, crypto, case_id, await cur.fetchall())


async def picture_of(conn: AsyncConnection, case_id: uuid.UUID, clip_id: uuid.UUID) -> tuple[str, str] | None:
    """Where the clip's picture is and the hash it must have (also for a removed clip: a figure already placed still
    needs it)."""
    cur = await conn.execute(
        "select image_path, sha256 from app.clips where case_id = %s and id = %s", (case_id, clip_id)
    )
    row = await cur.fetchone()
    return (row[0], row[1]) if row else None


async def rename(conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, clip_id: uuid.UUID, label: str) -> bool:
    sealed = await crypto.encrypt(conn, case_id, label.encode(), purpose=label_purpose(clip_id)) if label else None
    cur = await conn.execute(
        "update app.clips set label = %s where case_id = %s and id = %s returning 1", (sealed, case_id, clip_id)
    )
    return await cur.fetchone() is not None


async def remove(conn: AsyncConnection, case_id: uuid.UUID, clip_id: uuid.UUID) -> str:
    """Hides the clip. 'removed' when it was hidden now, 'already' when it had been, 'missing' when there is none."""
    cur = await conn.execute(
        "update app.clips set removed_at = now() where case_id = %s and id = %s and removed_at is null returning 1",
        (case_id, clip_id),
    )
    if await cur.fetchone() is not None:
        return "removed"
    cur = await conn.execute("select 1 from app.clips where case_id = %s and id = %s", (case_id, clip_id))
    return "already" if await cur.fetchone() is not None else "missing"
