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

from app.core.contracts.focus import SPOT_CHECK_SAMPLE_SIZE

SAMPLE_SIZE = SPOT_CHECK_SAMPLE_SIZE


def draw_entries(ids: list[uuid.UUID], seed: int, size: int = SAMPLE_SIZE) -> list[uuid.UUID]:
    """`size` of `ids` chosen by `seed` (all of them, sorted, when there are fewer). The order they arrive in does
    not change the draw."""
    ordered = sorted(ids)
    if len(ordered) <= size:
        return ordered
    return random.Random(seed).sample(ordered, size)  # noqa: S311  (a sample, not a secret)


async def find(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select id, entry_ids, answers, seed from app.focus_spot_checks where case_id = %s and focus_version_id = %s",
        (case_id, focus_version_id),
    )
    row = await cur.fetchone()
    return None if row is None else {"id": row[0], "entry_ids": list(row[1]), "answers": dict(row[2]), "seed": row[3]}


async def keep_drawable(
    conn: AsyncConnection, case_id: uuid.UUID, draw: dict[str, Any], none_pile: list[uuid.UUID]
) -> dict[str, Any]:
    """Make the stored draw hold only entries that exist and can be read, so the expert can always finish.

    A drawn entry without an answer that is gone (its page was cut again) or whose page is set aside is replaced by
    another entry of the pile not drawn yet, by the same seeded method; when the pile has none left the draw shrinks.
    A draw shorter than the sample (it shrank, and entries became readable again) is topped up the same way, and is
    then no longer finished while the new entries have no answer. An entry that has an answer stays drawn, with its
    answer (the report counts it). `none_pile` is the live pile (pages not set aside). Returns the draw as it now is."""
    ids: list[uuid.UUID] = draw["entry_ids"]
    live = await live_ids(conn, case_id, ids)
    dead = [i for i in ids if i not in live and str(i) not in draw["answers"]]
    short = max(0, SAMPLE_SIZE - len(ids))
    taken = set(ids)
    pool = [i for i in none_pile if i not in taken]
    if not dead and not (short and pool):
        return draw
    picks = draw_entries(pool, int(draw["seed"]), len(dead) + short)
    kept = [i for i in ids if i not in dead] + picks
    cur = await conn.execute(
        "update app.focus_spot_checks set entry_ids = %s,"
        " answered_at = case when cardinality(%s::uuid[]) = (select count(*) from jsonb_object_keys(answers))"
        " then coalesce(answered_at, now()) end"
        " where id = %s and entry_ids = %s",
        (kept, kept, draw["id"], ids),
    )
    if cur.rowcount == 1:
        return {**draw, "entry_ids": kept}
    cur = await conn.execute(  # someone else got there first, or this person may not change the draw
        "select id, entry_ids, answers, seed from app.focus_spot_checks where id = %s", (draw["id"],)
    )
    row = await cur.fetchone()
    return draw if row is None else {"id": row[0], "entry_ids": list(row[1]), "answers": dict(row[2]), "seed": row[3]}


async def intended_size(conn: AsyncConnection, case_id: uuid.UUID, version: int | None) -> int:
    """How many entries the draw is meant to hold: the sample size, or the whole pile when it is smaller. The pile
    counts entries on pages that are set aside, so a draw cut short by setting pages aside still reads as short."""
    cur = await conn.execute(
        "select count(*) from app.entry_focus_scores s join app.focus_versions v on v.id = s.focus_version_id"
        " join app.record_entries e on e.id = s.entry_id"
        " where s.case_id = %s and v.version = %s and s.band = 'none'",
        (case_id, version),
    )
    row = await cur.fetchone()
    return min(SAMPLE_SIZE, int(row[0]) if row else 0)


async def live_ids(conn: AsyncConnection, case_id: uuid.UUID, entry_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Those of `entry_ids` that still exist and whose page is not set aside."""
    cur = await conn.execute(
        "select e.id from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and e.id = any(%s) and not p.quarantined",
        (case_id, entry_ids),
    )
    return {row[0] for row in await cur.fetchall()}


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
        " and e.id = any(%s) and not p.quarantined"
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
