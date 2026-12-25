"""Screen 15's workspace: everything the expert writes beside, for one question (architecture 5.2).

Chips are the citable facts linked to the question (slice D's links behind a port), each with the words a
citation quotes, so the browser never builds citation text (rule 2). Guidance comes from slice D's table
behind a port, for `?on=` or else the dates the question is about (`guidance.dates_for`); `guidance_dates` says
which dates and where they came from, and `guidance_on` is the first of them. The points summary counts the points
not dismissed on each side, with the pack's labels, and the accounts that differ. The views and the legal test text
come from the packs (rule 11).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date

from fastapi import Request
from psycopg.rows import dict_row
from pydantic import BaseModel

from app.core.contracts.facts import Fact
from app.core.contracts.questions import confirmed_questions
from app.core.http import DbConn
from app.features.write import services
from app.features.write.answering import asked_of, test_for, views_for
from app.features.write.common import (
    Crypto,
    QuestionHeader,
    View,
    case_pack,
    citable,
    question_header,
    require_question,
)
from app.features.write.guidance import GuidanceDates, beside, consultation_day, dates_for
from app.features.write.lint_regex import without_clip_lines
from app.features.write.lint_store import LintCheck, checks_for, checks_not_run, open_issues
from app.features.write.ports import WorkspaceGuidance
from app.features.write.router import router
from app.features.write.routes_opinion import OpinionOut, opinion_out
from app.features.write.routes_witness import open_claims
from app.features.write.suggested import SuggestedFact, suggested_facts


class Chip(BaseModel):
    fact_id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    kind: str
    value: str
    event_date: date | None
    quote_verbatim: str
    fact_version: int


class SideCount(BaseModel):
    code: str
    label: str
    count: int


class PointsSummary(BaseModel):
    sides: list[SideCount]
    differ: int


class OpinionView(BaseModel):
    code: str
    label: str


class Workspace(BaseModel):
    question_id: uuid.UUID
    chips: list[Chip]
    unlinked: list[Chip] = []  # checked, but not linked to this question (U-004)
    guidance_on: date | None
    guidance_dates: list[GuidanceDates] = []  # the dates the guidance is for, and where each came from (WRONG-014)
    guidance: list[WorkspaceGuidance]
    other_guidance: list[WorkspaceGuidance] = []  # in force then, matched to no question asked (N-036)
    points: PointsSummary
    views: list[OpinionView]
    legal_test: str
    opinion: OpinionOut | None
    checks: list[LintCheck]
    not_run: list[str] = []
    question: QuestionHeader
    suggested: list[SuggestedFact] = []
    can_check: bool = False


@router.get("/cases/{case_id}/questions/{question_id}/workspace", response_model=Workspace)
async def workspace(
    case_id: uuid.UUID,
    question_id: uuid.UUID,
    request: Request,
    access: View,
    conn: DbConn,
    crypto: Crypto,
    on: date | None = None,
) -> Workspace:
    """The chips, guidance on the day, points summary, views, legal test and saved opinion for one question."""
    await require_question(conn, case_id, question_id)
    pack = await case_pack(request, conn, case_id)
    current = services.current()
    facts = await citable(request, conn, case_id)
    linked = await current.links.linked(conn, case_id, question_id, facts)
    cur = await conn.execute(
        "select id, bundle_page_no from app.pages where id = any(%s)", (list({f.page_id for f in facts}),)
    )
    pages = {r[0]: r[1] for r in await cur.fetchall()}
    chips = _chips(linked, pages)
    taken = {f.id for f in linked}
    opinion = await _opinion(conn, crypto, case_id, question_id, facts)
    if on is not None:
        dates = [GuidanceDates(start=on, end=on, source="asked")]
    else:
        asked = next((q for q in await confirmed_questions(conn, case_id) if q.id == question_id), None)
        dates = await dates_for(conn, case_id, pack, asked, lambda: current.birth_dates().dates_of_birth(conn, case_id))
        if not dates:
            cited = [c.fact_id for c in opinion.citation_refs] if opinion else []
            day = consultation_day(pack, facts, [f for f in linked if f.value], cited)
            dates = [GuidanceDates(start=day, end=day, source="entry")] if day else []
    guidance, other_guidance = await beside(conn, case_id, pack, [(d.start, d.end) for d in dates], current.guidance)
    kind, outside = await asked_of(conn, question_id)
    return Workspace(
        question_id=question_id,
        chips=chips,
        unlinked=_chips([f for f in facts if f.id not in taken], pages),
        guidance_on=dates[0].start if dates else None,
        guidance_dates=dates,
        guidance=guidance,
        other_guidance=other_guidance,
        points=await _summary(conn, crypto, case_id, question_id, pack.point_sides()),
        views=[OpinionView(**v) for v in views_for(pack, kind, outside=outside)],
        legal_test=test_for(pack, kind, outside=outside),
        opinion=opinion,
        checks=opinion.checks if opinion else checks_for([], written=False),
        not_run=opinion.not_run if opinion else [],
        question=await question_header(conn, pack, case_id, question_id),
        suggested=await suggested_facts(request, conn, case_id),
        can_check="fact.verify" in access.allowed_actions,
    )


def _chips(facts: Sequence[Fact], pages: dict[uuid.UUID, int]) -> list[Chip]:
    """The facts with words to quote, in page order, each carrying the quote a citation sends back."""
    return [
        Chip(
            fact_id=f.id,
            page_id=f.page_id,
            page_no=pages[f.page_id],
            kind=f.kind,
            value=f.value,
            event_date=f.event_date,
            quote_verbatim=f.value,
            fact_version=f.version,
        )
        for f in sorted(facts, key=lambda f: (pages[f.page_id], f.event_date or date.min, str(f.id)))
        if f.value
    ]


async def _summary(
    conn: DbConn, crypto: Crypto, case_id: uuid.UUID, question_id: uuid.UUID, sides: list[dict[str, str]]
) -> PointsSummary:
    cur = await conn.execute(
        "select side, count(*) from app.points where case_id = %s and question_id = %s and status <> 'dismissed'"
        " group by side",
        (case_id, question_id),
    )
    counts: dict[str, int] = {r[0]: r[1] for r in await cur.fetchall()}
    differ = sum(
        1 for c in await open_claims(conn, crypto, case_id) if (c.expert_verdict or c.verdict) == "contradicts"
    )
    return PointsSummary(sides=[SideCount(**s, count=counts.get(s["code"], 0)) for s in sides], differ=differ)


async def _opinion(
    conn: DbConn, crypto: Crypto, case_id: uuid.UUID, question_id: uuid.UUID, facts: Sequence[Fact]
) -> OpinionOut | None:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute("select * from app.opinions where case_id = %s and question_id = %s", (case_id, question_id))
        row = await cur.fetchone()
    if row is None:
        return None
    out = await opinion_out(conn, crypto, row, facts)
    out.lint = await open_issues(conn, crypto, case_id, row["id"])
    out.not_run = await checks_not_run(conn, case_id, row["id"])
    out.checks = checks_for(out.lint, out.not_run, written=bool(without_clip_lines(out.body).strip()))
    return out
