"""The version histories of a page (migration 0180, ninth review 1): its picture and its words.

Every writer is the worker's, inside a job on the case that reads the page. A write is idempotent through
`(page_id, source_event)`: the same event with the same content changes nothing. The same event with other content
(a job run again that read something else) is stored under the event with a number after it. A new picture carries the
open obligations to it (`review_obligations.carry_to_new_version`) in the same transaction. Nothing here is logged.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.core.crypto import CaseCrypto, DataKey
from app.core.words_fingerprint import WordForFingerprint, words_fingerprint
from app.features.pipeline import paths, review_obligations

BACKFILL = "backfill:0180"


@dataclass(frozen=True)
class SourceVersion:
    id: uuid.UUID
    picture_sha256: bytes | None
    rotation: int
    straightened: bool
    legacy: bool
    source_event: str


@dataclass(frozen=True)
class TextVersion:
    id: uuid.UUID
    words_fingerprint: bytes
    source_event: str


async def lock_pages(conn: AsyncConnection, page_ids: Iterable[uuid.UUID]) -> None:
    """Until the transaction ends, no one else writes a version of these pages, so what is read of them and the
    versions it is tied to are of one moment. Name them in page order, as every other holder of several takes them."""
    for page_id in dict.fromkeys(page_ids):
        await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"page_versions:{page_id}",))


async def current_source(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> SourceVersion | None:
    cur = await conn.execute(
        "select id, picture_sha256, rotation, straightened, legacy, source_event from app.page_source_versions"
        " where page_id = %s and case_id = %s and superseded_at is null",
        (page_id, case_id),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return SourceVersion(row[0], None if row[1] is None else bytes(row[1]), row[2], row[3], row[4], row[5])


async def current_text(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> TextVersion | None:
    cur = await conn.execute(
        "select id, words_fingerprint, source_event from app.page_text_versions"
        " where page_id = %s and case_id = %s and superseded_at is null",
        (page_id, case_id),
    )
    row = await cur.fetchone()
    return None if row is None else TextVersion(row[0], bytes(row[1]), row[2])


async def _unused_event(conn: AsyncConnection, table: str, page_id: uuid.UUID, event: str) -> str:
    cur = await conn.execute(
        f"select count(*) from app.{table} where page_id = %s and (source_event = %s or source_event like %s)",  # noqa: S608
        (page_id, event, f"{event}#%"),
    )
    row = await cur.fetchone()
    used = int(row[0]) if row else 0
    return f"{event}#{used + 1}" if used else event


async def new_source_version(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    event: str,
    picture_sha256: bytes | None,
    *,
    rotation: int = 0,
    straightened: bool = False,
    force: bool = False,
) -> uuid.UUID | None:
    """The page's picture is this one now. The current version is kept when it is the same picture (`force`: a new
    version even so). None when another case holds the page's versions."""
    await lock_pages(conn, [page_id])
    current = await current_source(conn, case_id, page_id)
    if (
        not force
        and current is not None
        and picture_sha256 is not None
        and (current.picture_sha256, current.rotation, current.straightened) == (picture_sha256, rotation, straightened)
    ):
        return current.id
    if force and current is not None and current.source_event.split(":")[0] == event.split(":")[0]:
        return current.id
    event = await _unused_event(conn, "page_source_versions", page_id, event)
    if current is not None:
        await conn.execute("update app.page_source_versions set superseded_at = now() where id = %s", (current.id,))
    cur = await conn.execute(
        "insert into app.page_source_versions"
        " (case_id, page_id, picture_sha256, rotation, straightened, source_event)"
        " values (%s, %s, %s, %s, %s, %s) on conflict do nothing returning id",
        (case_id, page_id, picture_sha256, rotation, straightened, event),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    made = uuid.UUID(str(row[0]))
    if current is not None:
        await review_obligations.carry_to_new_version(conn, case_id, current.id, page_id, made)
    return made


async def ensure_source(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, event: str) -> uuid.UUID | None:
    """The current source version, made (with no picture hash) if the page has none."""
    current = await current_source(conn, case_id, page_id)
    return current.id if current else await new_source_version(conn, case_id, page_id, event, None)


async def new_text_version(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    event: str,
    words: Sequence[WordForFingerprint],
    crypto: CaseCrypto,
) -> uuid.UUID | None:
    """The page's words are these now, read from its current picture."""
    await lock_pages(conn, [page_id])
    source = await ensure_source(conn, case_id, page_id, f"reconcile:{event}")
    if source is None:
        return None
    key = DataKey(plaintext=await crypto.key(conn, case_id, create=True), wrapped=b"")
    found = bytes(words_fingerprint(key, words))
    current = await current_text(conn, case_id, page_id)
    if current is not None and current.source_event.split("#")[0] == event and current.words_fingerprint == found:
        return current.id
    event = await _unused_event(conn, "page_text_versions", page_id, event)
    if current is not None:
        await conn.execute("update app.page_text_versions set superseded_at = now() where id = %s", (current.id,))
    cur = await conn.execute(
        "insert into app.page_text_versions"
        " (case_id, page_id, source_version_id, words_fingerprint, word_count, source_event)"
        " values (%s, %s, %s, %s, %s, %s) on conflict do nothing returning id",
        (case_id, page_id, source, found, len(words), event),
    )
    row = await cur.fetchone()
    return None if row is None else uuid.UUID(str(row[0]))


async def stored_words(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, page_id: uuid.UUID
) -> list[WordForFingerprint]:
    """The page's stored words, opened, in `n` order. The positions are read as doubles: the database prints a 4-byte
    float with six digits, which is not the number it holds."""
    cur = await conn.execute(
        "select word_id, n, polygon::float8[], text, handwritten, struck from app.ocr_words where page_id = %s"
        " order by n",
        (page_id,),
    )
    return [
        WordForFingerprint(
            r[0],
            r[1],
            r[2],
            await crypto.decrypt(conn, case_id, bytes(r[3]), purpose=paths.word_purpose(page_id, r[0])),
            r[4],
            r[5],
        )
        for r in await cur.fetchall()
    ]
