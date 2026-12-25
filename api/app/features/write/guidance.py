"""The guidance shown beside an opinion (N-036): for the day of the consultation the opinion is about, with
whatever matches none of the questions asked set apart (`core/contracts/guidance`)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date

from psycopg import AsyncConnection

from app.core.contracts.facts import Fact
from app.core.contracts.guidance import split_by_questions
from app.core.contracts.questions import confirmed_questions
from app.core.packs import MergedPack
from app.features.write.ports import GuidanceInForce, WorkspaceGuidance


def consultation_day(
    pack: MergedPack, facts: Sequence[Fact], linked: Sequence[Fact], cited: Sequence[uuid.UUID]
) -> date | None:
    """A consultation is an entry of a kind the pack gives an author. In order: the first one the opinion
    cites, the earliest one linked to the question, then the same two among entries of any kind."""
    visits = {str(k["key"]) for k in pack.fact_kinds() if k.get("author_field")}
    by_id = {f.id: f for f in facts}
    quoted = [by_id[i] for i in cited if i in by_id]
    earliest = sorted(linked, key=lambda f: f.event_date or date.max)
    for entries, any_kind in ((quoted, False), (earliest, False), (quoted, True), (earliest, True)):
        for f in entries:
            if f.event_date and (any_kind or f.kind in visits):
                return f.event_date
    return None


async def beside(
    conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, on: date | None, book: GuidanceInForce
) -> tuple[list[WorkspaceGuidance], list[WorkspaceGuidance]]:
    """(matched, other) guidance in force on `on`."""
    if on is None:
        return [], []
    rows = {g.code: g for g in await book.in_force(conn, case_id, pack, on)}
    wordings = [q.wording for q in await confirmed_questions(conn, case_id)]
    matched, other = split_by_questions([g.model_dump() for g in rows.values()], pack, wordings)
    return [rows[r["code"]] for r in matched], [rows[r["code"]] for r in other]
