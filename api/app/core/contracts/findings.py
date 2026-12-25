"""The "things to look at" that nobody has decided yet (slice D owns `findings`; screen 13).

- `undecided_finding_ids(conn, case_id)`: the ones the checks still find (`open`) and the named expert has not decided,
  oldest first. One a later run no longer finds (`gone`) is left out, and is back if a run finds it again. Slice D's
  Today item counts the same ones. The report's final check and signing wait until there are none; the checks can run
  again after the final check passed, so signing asks again.

It runs on the caller's connection under row-level security: someone who cannot see the case's content gets []. An
empty list therefore means "all decided" only for someone who may read the case, or in the case's own job. Ids only:
what a finding says stays on screen 13.
"""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection


async def undecided_finding_ids(conn: AsyncConnection, case_id: uuid.UUID) -> list[uuid.UUID]:
    cur = await conn.execute(
        "select id from app.findings where case_id = %s and status = 'open' and decision is null"
        " order by created_at, id",
        (case_id,),
    )
    return [row[0] for row in await cur.fetchall()]
