"""A lane call's row in `app.ai_request_slots`: the shared quota of decision 0049 (migration 0094).

`queue` adds a waiting row, `admit` asks `app.ai_lane_admit` to grant it, and `close` settles, releases (nothing
spent) or charges it. `now` is for tests; without it the database's own clock is used. Numbers and ids only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection

from app.core.ai.lane_quota import lane_role
from app.core.config import LaneConfig


@dataclass(frozen=True)
class Grant:
    """`granted`, or why not. `wait_seconds` None: a call this size can never be admitted."""

    granted: bool
    wait_seconds: float | None
    reason: str | None


async def queue(conn: AsyncConnection, job_id: uuid.UUID, provider: str, *, now: datetime | None = None) -> uuid.UUID:
    """A new waiting row of this job. Each call has its own: its reservation is its own."""
    cur = await conn.execute(
        "insert into app.ai_request_slots (job_id, case_id, provider, requested_at, polled_at)"
        " select %s, case_id, %s, coalesce(%s, now()), coalesce(%s, now()) from app.jobs where id = %s returning id",
        (job_id, provider, now, now, job_id),
    )
    row = await cur.fetchone()
    assert row is not None  # the job row must exist: its own job is running this call
    return row[0]  # type: ignore[no-any-return]


async def admit(
    conn: AsyncConnection,
    slot_id: uuid.UUID,
    lane: LaneConfig,
    input_tokens: int,
    max_tokens: int,
    *,
    now: datetime | None = None,
) -> Grant:
    """One poll. The lane's lock is held to the end of the transaction, so commit straight after."""
    assert lane_role(lane.lane)
    cur = await conn.execute(
        "select granted, wait_seconds, reason from app.ai_lane_admit("
        "%s, %s, %s, %s::int, %s::int, %s::bigint, %s::int, %s::int, %s::int, %s::int, %s::int, %s::timestamptz)",
        (
            slot_id,
            input_tokens,
            max_tokens,
            lane.input_tpm,
            lane.output_tpm,
            lane.tokens_per_day,
            lane.rpm,
            lane.concurrency,
            lane.burst,
            lane.max_reservation,
            lane.max_in_flight,
            now,
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    return Grant(row[0], row[1], row[2])


async def close(
    conn: AsyncConnection, slot_id: uuid.UUID, spent_input: int, spent_output: int, *, now: datetime | None = None
) -> None:
    """The call has ended: what it is charged, output already weighted by the lane's burndown."""
    await conn.execute(
        "update app.ai_request_slots set in_flight = false, spent_input = %s, spent_output = %s,"
        " settled_at = coalesce(%s, clock_timestamp()) where id = %s and granted_at is not null",
        (spent_input, spent_output, now, slot_id),
    )


async def discard(conn: AsyncConnection, slot_id: uuid.UUID) -> None:
    """Drop a row that is still waiting (the call gave up, or can never be admitted)."""
    await conn.execute("delete from app.ai_request_slots where id = %s and granted_at is null", (slot_id,))
