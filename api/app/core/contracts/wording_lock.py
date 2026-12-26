"""A case's wording lock: what keeps a report from being signed while a model is reading the expert's words.

The record of such a call (`ai_calls`) is committed only when the model has answered, so until then signing cannot see
that the help was used, and the sealed report would leave it out. Whoever asks a model to read the words (slice E's
opinion check, slice F's final check) holds the lock shared to the end of the transaction that stores the call;
signing takes it alone, and does not wait. Ids only.
"""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection

_KEY = "hashtextextended('wording:' || %s::text, 0)"


async def hold_for_a_check(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """Take it shared, to the end of the transaction, before the model is asked. Checks do not wait for each other."""
    await conn.execute(f"select pg_advisory_xact_lock_shared({_KEY})".encode(), (case_id,))


async def try_hold_for_signing(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Take it alone, to the end of the transaction, or answer False at once when a check holds it."""
    cur = await conn.execute(f"select pg_try_advisory_xact_lock({_KEY})".encode(), (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])
