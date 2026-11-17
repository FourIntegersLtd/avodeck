"""Slice B, focused review: the spot check of the "not matched" pile (decision 0039).

A seeded random sample of the entries in the `none` pile, kept for the focus version so that asking again shows the
same entries, and the expert's answer for each. Ids and answers only (rule 6). The database refuses an answer that is
changed or for an entry that was not drawn (0231).
"""

from __future__ import annotations

import json
import random
import secrets
import uuid
from typing import Any

from psycopg import AsyncConnection

SAMPLE_SIZE = 5


def draw_entries(ids: list[uuid.UUID], seed: int, size: int = SAMPLE_SIZE) -> list[uuid.UUID]:
    """`size` of `ids` chosen by `seed` (all of them, sorted, when there are fewer). The order they arrive in does
    not change the draw."""
    ordered = sorted(ids)
    if len(ordered) <= size:
        return ordered
    return random.Random(seed).sample(ordered, size)  # noqa: S311  (a sample, not a secret)


async def find(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select id, entry_ids, answers from app.focus_spot_checks where case_id = %s and focus_version_id = %s",
        (case_id, focus_version_id),
    )
    row = await cur.fetchone()
    return None if row is None else {"id": row[0], "entry_ids": list(row[1]), "answers": dict(row[2])}


async def create(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    person_id: uuid.UUID,
    none_pile: list[uuid.UUID],
) -> None:
    """Keep one draw for the version (a second request at the same moment keeps the first)."""
    seed = secrets.randbits(62)
    drawn = draw_entries(none_pile, seed)
    await conn.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by, answered_at)"
        " values (%s, %s, %s, %s, %s, case when cardinality(%s::uuid[]) = 0 then now() end)"
        " on conflict (case_id, focus_version_id) do nothing",
        (case_id, focus_version_id, seed, drawn, person_id, drawn),
    )


async def entries(
    conn: AsyncConnection, case_id: uuid.UUID, entry_ids: list[uuid.UUID], person_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The drawn entries in page order, each with whether `person_id` has read its page."""
    cur = await conn.execute(
        "select e.id, e.kind, e.event_date, p.bundle_page_no,"
        " exists (select 1 from app.page_reads r where r.page_id = p.id and r.person_id = %s)"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and e.id = any(%s)"
        " order by p.bundle_page_no, e.first_n",
        (person_id, case_id, entry_ids),
    )
    out: list[dict[str, Any]] = []
    for entry_id, kind, event_date, page_no, read in await cur.fetchall():
        out.append({"id": entry_id, "kind": kind, "event_date": event_date, "page": page_no, "read": bool(read)})
    return out


async def record_answer(conn: AsyncConnection, draw_id: uuid.UUID, entry_id: uuid.UUID, answer: str) -> None:
    """Set the answer for one drawn entry and note when the last one was given."""
    await conn.execute(
        "update app.focus_spot_checks set answers = answers || %s::jsonb where id = %s",
        (json.dumps({str(entry_id): answer}), draw_id),
    )
    await conn.execute(
        "update app.focus_spot_checks set answered_at = now()"
        ""
        " where id = %s and answered_at is null"
        " and (select count(*) from jsonb_object_keys(answers)) = cardinality(entry_ids)",
        (draw_id,),
    )
