"""When each entry of a case reached the clinician, worked out from the record as it stands.

The `rerun_checks` job stores the answer on each fact. The screens work it out again for the facts nothing has
stored yet, so a freshly read case is not all "not known" until the expert presses "Check again" (N-007, U-007).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection

from app.core.contracts import availability as evidence
from app.core.packs import MergedPack
from app.features.understand import availability


@dataclass(frozen=True)
class WorkedOut:
    worked: dict[uuid.UUID, availability.Availability]
    stored: dict[uuid.UUID, tuple[datetime | None, str | None]]
    """What each fact has stored now: (`available_at`, `availability_basis`)."""


async def work_out(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack) -> WorkedOut:
    """Availability of every fact that is not rejected."""
    positions = await evidence.fact_positions(conn, case_id)
    own = sorted(pack.own_record_sources())
    cur = await conn.execute(
        "select f.id, f.page_id, f.kind, f.event_date, coalesce(p.source_type = any (%s), false),"
        " f.available_at, f.availability_basis from app.facts f join app.pages p on p.id = f.page_id"
        " where f.case_id = %s and f.status <> 'rejected'",
        (own, case_id),
    )
    rows = await cur.fetchall()
    placed = [availability.Placed(r[0], r[1], positions.get(r[0], 0), r[2], r[3], bool(r[4])) for r in rows]
    marks = [
        availability.Mark(e.page_id, e.kind, e.date, e.position)
        for e in await evidence.evidence_for_case(conn, case_id)
    ]
    cur = await conn.execute(
        "select fact_id, (available_at at time zone 'UTC')::date, unknown, created_at"
        " from app.availability_overrides where case_id = %s",
        (case_id,),
    )
    overrides = [availability.Override(r[0], r[1], bool(r[2]), r[3]) for r in await cur.fetchall()]
    worked = availability.compute(placed, marks, pack.arriving_kinds(), overrides)
    return WorkedOut(worked, {r[0]: (r[5], r[6]) for r in rows})
