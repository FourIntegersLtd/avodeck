"""Clips in the report (decision 0040): the marker slice E and F share, and the check that markers and saved refs agree.

A clip is a picture of part of a page that the expert saved. In the text of a report section or an opinion it is
placed with a marker `[[clip:n]]` alone on its own line, mirroring `[[cite:n]]` (citations.py); the n-th `ClipRef`
names the clip. Numbers run 1..k in the order the markers first appear, and each ref has exactly one marker.
`clip_problems()` says where text and refs disagree. Pure functions; problems carry fixed codes and marker numbers
only, never the text (rule 6). A clip is not a fact: rule 2's check does not apply to it.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from typing import Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict, Field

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


async def known_clips(conn: AsyncConnection, case_id: uuid.UUID, clip_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Which of `clip_ids` are clips of this case. A removed clip still is (a figure already placed keeps its
    picture); a clip of another case, or an id that is no clip, is not. Runs on the caller's connection, so row-level
    security applies: someone who may not see the case knows no clips. The check slices E and F make before saving
    the clips a text places."""
    wanted = list(set(clip_ids))
    if not wanted:
        return set()
    cur = await conn.execute("select id from app.clips where case_id = %s and id = any(%s)", (case_id, wanted))
    return {row[0] for row in await cur.fetchall()}


__all__ = ["ClipProblem", "ClipProblemCode", "ClipRef", "clip_problems", "known_clips", "markers"]
