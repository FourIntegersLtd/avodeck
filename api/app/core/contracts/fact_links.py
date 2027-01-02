"""Facts tied to questions (slice D owns `fact_question_links`; slice E reads them here).

Only links the named expert confirmed count (state-machines.md "Fact-question link"): suggested,
rejected and stale links never do, nor a confirmed link whose fact is no longer checked (verified or
edited), or is flagged "Please check" (as in citable_facts): slice D cannot see slice B's fact
changes, so such a link stays 'confirmed' in the table.
`confirm_link` is the one write other slices may make: the named expert tying a checked fact to a
question by hand (the same row and audit as slice D's `POST /fact-links`).
Runs on the caller's connection, so row-level security applies.
"""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection

from app.core import audit
from app.core.contracts.fact_flags import RECHECK
from app.core.contracts.facts import CITABLE_STATUSES

CONFIRMED = "confirmed"


async def confirmed_links(
    conn: AsyncConnection, case_id: uuid.UUID, question_id: uuid.UUID | None = None
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Question id to the ids of the facts the expert confirmed for it (only questions that have any)."""
    sql = (
        "select l.question_id, l.fact_id from app.fact_question_links l"
        " join app.facts f on f.id = l.fact_id"
        " where l.case_id = %s and l.status = %s and f.status = any(%s)"
        " and not exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = %s)"
        " and cardinality(f.needs_resolution) = 0"
    )
    params: list[object] = [case_id, CONFIRMED, sorted(CITABLE_STATUSES), RECHECK]
    if question_id is not None:
        sql += " and l.question_id = %s"
        params.append(question_id)
    cur = await conn.execute(sql, params)
    links: dict[uuid.UUID, set[uuid.UUID]] = {}
    for question, fact in await cur.fetchall():
        links.setdefault(question, set()).add(fact)
    return links


async def confirm_link(
    conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID, question_id: uuid.UUID
) -> uuid.UUID:
    """Add the link as confirmed by the signed-in expert, or confirm the one there is; returns its id.

    The caller checks `link.decide`-level access, that the fact is checked and the question confirmed.
    No commit: it joins the caller's transaction.
    """
    cur = await conn.execute(
        "insert into app.fact_question_links (case_id, fact_id, question_id, source, status, decided_by, decided_at)"
        " values (%s, %s, %s, 'expert', 'confirmed', app.current_person_id(), now())"
        " on conflict (case_id, fact_id, question_id) do update set status = 'confirmed',"
        " decided_by = app.current_person_id(), decided_at = now(), version = app.fact_question_links.version + 1"
        " returning id",
        (case_id, fact_id, question_id),
    )
    row = await cur.fetchone()
    assert row is not None
    link_id: uuid.UUID = row[0]
    await audit.record(conn, action="link.added", target=f"fact_question_link:{link_id}", case_id=case_id)
    return link_id
