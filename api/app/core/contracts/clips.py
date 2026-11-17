"""Clips in the report (decision 0040): the marker slice E and F share, and the check that markers and saved refs agree.

A clip is a picture of part of a page that the expert saved. In the text of a report section or an opinion it is
placed with a marker `[[clip:n]]` alone on its own line, mirroring `[[cite:n]]` (citations.py); the n-th `ClipRef`
names the clip. Numbers run 1..k in the order the markers first appear, and each ref has exactly one marker.
`clip_problems()` says where text and refs disagree. Pure functions; problems carry fixed codes and marker numbers
only, never the text (rule 6). A clip is not a fact: rule 2's check does not apply to it.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable, Sequence
from typing import Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict, Field

from app.core.crypto import CaseCrypto
from app.core.storage import CaseFileStorage

_MARKER = re.compile(r"\[\[clip:(\d+)\]\]")

ClipProblemCode = Literal["unknown_marker", "unused_ref", "numbering", "not_alone"]


class ClipRef(BaseModel):
    """The n-th clip placed in a body of text. `caption` is a short label the expert may add."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    clip_id: uuid.UUID
    caption: str | None = Field(default=None, max_length=300, exclude_if=lambda v: v is None)


class ClipProblem(BaseModel):
    """One way the text and its clip refs disagree. `marker` is the number in `[[clip:n]]`, or the position (from 1)
    of the ref for `unused_ref`."""

    model_config = ConfigDict(frozen=True)

    code: ClipProblemCode
    marker: int


class ClipRow(BaseModel):
    """What a report needs to know about a clip: where it came from and the stored picture's hash and size. Never the
    label. `removed` clips are included: a figure keeps its picture."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    region: list[float]
    sha256: str
    width_px: int
    height_px: int
    removed: bool
    image_path: str = Field(default="", exclude=True)


class ClipImage(BaseModel):
    """A clip's picture, opened and checked against its stored hash."""

    model_config = ConfigDict(frozen=True)

    jpeg: bytes
    sha256: str
    page_no: int
    width_px: int
    height_px: int


class ClipUnavailable(Exception):
    """The clip is not of this case, or its picture is missing, cannot be opened or no longer matches its hash.
    Carries no clip id, path or words (rule 6)."""


def markers(body: str) -> list[int]:
    """The clip numbers in the text, in the order they appear."""
    return [int(n) for n in _MARKER.findall(body)]


def clip_problems(body: str, refs: Sequence[ClipRef]) -> list[ClipProblem]:
    """Every way the text and refs disagree, in this order: markers sharing a line with other text (`not_alone`),
    markers with no ref (`unknown_marker`), markers out of order or placed twice (`numbering`: a number first seen
    after a larger one, or seen again), then refs with no marker (`unused_ref`). Empty means they agree."""
    problems: list[ClipProblem] = []
    for line in body.splitlines():
        found = markers(line)
        if found and _MARKER.sub("", line).strip() or len(found) > 1:
            problems.extend(ClipProblem(code="not_alone", marker=n) for n in found)
    used = markers(body)
    unknown: set[int] = set()
    for n in used:
        if not 1 <= n <= len(refs) and n not in unknown:
            unknown.add(n)
            problems.append(ClipProblem(code="unknown_marker", marker=n))
    seen: set[int] = set()
    flagged: set[int] = set()
    largest = 0
    for n in used:
        if not 1 <= n <= len(refs):
            continue
        if (n in seen or n < largest) and n not in flagged:
            flagged.add(n)
            problems.append(ClipProblem(code="numbering", marker=n))
        seen.add(n)
        largest = max(largest, n)
    problems.extend(ClipProblem(code="unused_ref", marker=n) for n in range(1, len(refs) + 1) if n not in set(used))
    return problems


async def clip_rows(
    conn: AsyncConnection, case_id: uuid.UUID, clip_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ClipRow]:
    """The given clips that belong to the case, removed ones included. Works for the API (as the person, who must be
    able to view the case's content) and for the case's own worker job; the worker has no grant on the clips table, so
    this goes through `app.clip_rows` (migration 0614), which answers for nobody else."""
    ids = list(dict.fromkeys(clip_ids))
    if not ids:
        return {}
    cur = await conn.execute(
        "select id, page_id, page_no, region, image_path, sha256, width_px, height_px, removed"
        " from app.clip_rows(%s, %s::uuid[])",
        (case_id, ids),
    )
    return {
        r[0]: ClipRow(
            id=r[0],
            page_id=r[1],
            page_no=r[2],
            region=[float(x) for x in r[3]],
            image_path=r[4],
            sha256=r[5],
            width_px=r[6],
            height_px=r[7],
            removed=r[8],
        )
        for r in await cur.fetchall()
    }


async def known_clips(conn: AsyncConnection, case_id: uuid.UUID, clip_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Which of the ids are clips of this case. A removed clip still is (a figure already placed keeps its picture); a
    clip of another case, or an id that is no clip, is not. Someone who may not see the case's content knows no clips.
    The check slices E and F make before saving the clips a text places."""
    return set(await clip_rows(conn, case_id, clip_ids))


async def clip_image(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    clip_id: uuid.UUID,
    *,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    row: ClipRow | None = None,
) -> ClipImage:
    """The clip's picture, opened from the sealed store and checked against the stored hash. Fails closed with
    `ClipUnavailable`: it never returns other bytes. Pass `row` when the caller already has it (same case)."""
    found = row if row is not None else (await clip_rows(conn, case_id, [clip_id])).get(clip_id)
    if found is None or not found.image_path:
        raise ClipUnavailable
    try:
        data = await crypto.decrypt(conn, case_id, await storage.get(found.image_path), purpose=found.image_path)
    except Exception as exc:  # noqa: BLE001 - missing, unsealed or unopenable all mean the same: do not print it
        raise ClipUnavailable from exc
    if hashlib.sha256(data).hexdigest() != found.sha256:
        raise ClipUnavailable
    return ClipImage(
        jpeg=data, sha256=found.sha256, page_no=found.page_no, width_px=found.width_px, height_px=found.height_px
    )


__all__ = [
    "ClipImage",
    "ClipProblem",
    "ClipProblemCode",
    "ClipRef",
    "ClipRow",
    "ClipUnavailable",
    "clip_image",
    "clip_problems",
    "clip_rows",
    "known_clips",
    "markers",
]
