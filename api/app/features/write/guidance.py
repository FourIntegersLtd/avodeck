"""The guidance shown beside an opinion (N-036, WRONG-014): for the time the question is about, with whatever matches
none of the questions asked set apart (`core/contracts/guidance`).

`dates_for` says which dates and where they came from. A period of care someone confirmed comes first: the one the
named expert set for the issues (while focused review is on), else the case's own. A date in the question's wording
outside it is added, never dropped. With no such period: the question's wording, then the date of the event the expert
confirmed. The date of one entry is the last resort, and the screen says that it is only that."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Collection, Sequence
from datetime import date
from typing import Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict

from app.core.contracts import focus
from app.core.contracts.facts import Fact
from app.core.contracts.guidance import split_by_questions
from app.core.contracts.questions import Question, confirmed_questions
from app.core.packs import MergedPack
from app.features.write.ports import GuidanceInForce, WorkspaceGuidance
from app.features.write.question_dates import days_named


class GuidanceDates(BaseModel):
    """Days the guidance was looked up for, both ends included, and where they came from: `period` the one confirmed
    for the issues, `case` the case's own period of care, `question` the question's wording, `event` the days around
    the confirmed date of the event, `entry` the date of one entry, `asked` the day the request named."""

    model_config = ConfigDict(frozen=True)

    start: date
    end: date
    source: Literal["period", "case", "question", "event", "entry", "asked"]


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


async def dates_for(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    question: Question | None,
    births: Callable[[], Awaitable[Collection[date]]],
) -> list[GuidanceDates]:
    """The dates the question is about, or none when nothing but an entry could give one."""
    period, event = await _confirmed(conn, case_id)
    named = days_named(question.wording, pack) if question else None
    if question and named:  # the dates of birth are sealed: opened only when there is a date to compare
        named = days_named(question.wording, pack, births=await births())
    asked = GuidanceDates(start=named[0], end=named[1], source="question") if named else None
    if period:
        outside = asked and not (period.start <= asked.start and asked.end <= period.end)
        return [period, asked] if asked and outside else [period]
    found = asked or event
    return [found] if found else []


async def _confirmed(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[GuidanceDates | None, GuidanceDates | None]:
    """(the confirmed period of care, the days around the confirmed date of the event)."""
    event = None
    settings = await focus.version_settings(conn, case_id) if await focus.on_for_case(conn, case_id) else None
    if settings and settings.period:
        days = settings.period
        if days.source == "expert":
            return GuidanceDates(start=days.start, end=days.end, source="period"), None
        event = GuidanceDates(start=days.start, end=days.end, source="event")
    cur = await conn.execute(
        "select period_start, period_end from app.cases where id = %s and period_start <= period_end", (case_id,)
    )
    row = await cur.fetchone()
    return (GuidanceDates(start=row[0], end=row[1], source="case") if row else None), event


async def beside(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    spans: Sequence[tuple[date, date]],
    book: GuidanceInForce,
) -> tuple[list[WorkspaceGuidance], list[WorkspaceGuidance]]:
    """(matched, other) guidance in force in any of `spans`, each version once."""
    rows = {
        (g.code, g.version_label): g
        for start, end in spans
        for g in await book.in_force(conn, case_id, pack, start, end)
    }
    if not rows:
        return [], []
    wordings = [q.wording for q in await confirmed_questions(conn, case_id)]
    matched, other = split_by_questions([g.model_dump() for g in rows.values()], pack, wordings)
    return [rows[r["code"], r["version_label"]] for r in matched], [rows[r["code"], r["version_label"]] for r in other]
