"""The reads only these routes need; states and regions themselves come from `core/contracts/page_states.py`."""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection


async def page_id(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> uuid.UUID | None:
    cur = await conn.execute(
        "select id from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s",
        (case_id, page_no),
    )
    row = await cur.fetchone()
    return row[0] if row else None
