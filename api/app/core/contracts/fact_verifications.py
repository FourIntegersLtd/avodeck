"""The fact check log (slice B owns `fact_verifications`; slice A writes its re-map rows here).

When a page is read again (turned or typed out), slice A carries each checked fact onto the new words
that still show its value and logs one `remapped` row per fact, with no person (the job did it).
Runs on the job's connection, so row-level security applies.
"""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection

from app.core.contracts.fact_values import sealing_ready

REMAPPED = "remapped"


async def log_remaps(
    conn: AsyncConnection, case_id: uuid.UUID, moved: list[tuple[uuid.UUID, list[str], list[str]]]
) -> None:
    """One `remapped` row per fact (fact, old words, new words) a re-read moved onto new words. The value is the
    fact's own, copied as it is stored (sealed or not)."""
    sealed, copy = "", ""
    if await sealing_ready(conn):
        sealed, copy = ", old_value_sealed, new_value_sealed", ", f.value_sealed, f.value_sealed"
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value, new_value,"
            f" old_word_ids, new_word_ids{sealed})"
            f" select f.case_id, f.id, null, %s, f.value, f.value, %s::text[], %s::text[]{copy}"
            " from app.facts f where f.case_id = %s and f.id = %s",  # noqa: S608 (fixed fragments)
            [(REMAPPED, old, new, case_id, f) for f, old, new in moved],
        )
