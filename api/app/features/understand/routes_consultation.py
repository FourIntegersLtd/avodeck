"""Screen 12: one consultation as the clinician saw it (architecture 5.2 "12 One consultation").

What had arrived by the day of the visit, what came later (counted, kept apart) and what nobody can
tell ("not known", never placed before the visit). The title and the guidance in force on the day
come from the pack. `?on=` shows the record as it stood on another day. The version of each guideline
shown is recorded for the case; a later change to that pack entry is listed in `guidance_changed`.
The named expert changes when something arrived (`availability.override`, always with a reason,
appended and audited; the latest wins) and adds a note on the visit (`consultation.note`). A note is
its author's own: nobody else sees it, and its author may still change it after the named expert changes.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import Depends, Query, Request
from pydantic import BaseModel, Field, model_validator

from app.core import audit
from app.core.auth.access import CaseAccess, check_case_access, require_case_access
from app.core.contracts.guidance import split_by_questions
from app.core.contracts.questions import confirmed_questions
from app.core.http import DbConn
from app.features.understand import guidelines, named, repo
from app.features.understand.as_seen import SeenItem
from app.features.understand.as_seen import as_seen as seen_on
from app.features.understand.availability import AvailabilityBasis, basis_of
from app.features.understand.common import case_pack, not_found, undated_entry
from app.features.understand.guidelines import in_force
from app.features.understand.lanes import is_own_record
from app.features.understand.router import router

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Override = Annotated[CaseAccess, Depends(require_case_access("availability.override"))]


class Entry(BaseModel):
    fact_id: uuid.UUID
    kind: str
    page_no: int
    event_date: date | None
    available_at: date | None
    status: str
    date_to_check: bool = False  # a suggestion whose date needs checking on the page
    checked: bool
    """The server's word on whether the expert has checked this (`verified` or `edited`)."""
    summary: str | None = None
    source: str | None = None
    has_finding: bool = False
    author_line: str | None = None
    availability_basis: AvailabilityBasis | None = None
    """How `available_at` was worked out (`software_label` means only the software's page label decided it)."""


class Box(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class PageMark(BaseModel):
    """Where an entry sits on the visit's page (a share of the page, 0 to 1): the visit, or a later entry to blur."""

    fact_id: uuid.UUID
    role: Literal["entry", "later"]
    box: Box


class Guidance(BaseModel):
    code: str
    title: str | None
    version_label: str
    url: str | None


class Consultation(BaseModel):
    title: str
    entry: Entry
    visible: list[Entry]
    later_count: int
    later: list[Entry]
    unknown: list[Entry]
    guidance: list[Guidance]
    other_guidance: list[Guidance] = []
    """In force that day, but on a subject none of the questions is on (shown apart, never dropped)."""
    guidance_changed: list[str] = []
    on: date
    note: str | None
    question_numbers: list[int] = []
    named_by_numbers: list[int] = []
    """Questions whose wording names this visit's date (a mention, not a link)."""
    seen_title: str | None = None
    unseen_title: str | None = None
    page_marks: list[PageMark] = []
    own_record: bool = True
    """False for an entry from someone else's records: the pack's "as the clinician saw it" words do not fit."""


def _author_line(pack: Any, fact: repo.SeenFact) -> str | None:
    """Who saw the patient (the field the pack names for the kind) and how the pack words the visit."""
    field = next((k.get("author_field") for k in pack.fact_kinds() if k["key"] == fact.kind), None)
    who = fact.fields.get(field) if field else None
    modes = pack.vocabulary.get("visit_modes")
    mode = modes.get(fact.kind) if isinstance(modes, dict) else None
    parts = [p for p in (who if isinstance(who, str) else None, mode) if p]
    return " · ".join(parts) or None


def _mark(fact: repo.SeenFact, role: Literal["entry", "later"]) -> PageMark | None:
    try:
        return PageMark(fact_id=fact.fact_id, role=role, box=Box(**fact.bbox))
    except (TypeError, ValueError):
        return None  # no usable box for this entry


def _entry(fact: repo.SeenFact, flagged: set[uuid.UUID] = frozenset(), pack: Any = None) -> Entry:  # type: ignore[assignment]
    return Entry(
        author_line=_author_line(pack, fact) if pack is not None else None,
        fact_id=fact.fact_id,
        kind=fact.kind,
        page_no=fact.page_no,
        event_date=fact.event_date,
        available_at=fact.available_at,
        status=fact.status,
        date_to_check=repo.date_to_check(fact),
        checked=repo.is_checked(fact),
        summary=repo.summary_of(fact),
        source=fact.source,
        has_finding=fact.fact_id in flagged,
        availability_basis=(
            basis_of(fact.kind, fact.stored_basis, fact.override, pack.arriving_kinds()) if pack is not None else None
        ),
    )


def _word(pack: Any, key: str) -> str | None:
    word = pack.vocabulary.get(key)
    return word if isinstance(word, str) else None


@router.get("/cases/{case_id}/consultations/{fact_id}", response_model=Consultation)
async def consultation(
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    access: View,
    request: Request,
    conn: DbConn,
    as_seen: Annotated[bool, Query(description="The basic view always shows the day as seen.")] = True,
    on: Annotated[
        date | None, Query(description="Show the record as it stood on this day (default: the visit).")
    ] = None,
) -> Consultation:
    pack = await case_pack(request, conn, case_id)
    facts = await repo.visible_facts(request, conn, case_id)
    by_id = {f.fact_id: f for f in facts}
    visit = by_id.get(fact_id)
    if visit is None:
        raise not_found()
    on = on or visit.event_date or visit.available_at
    if on is None:
        raise undated_entry(visit.page_no)
    flagged = await repo.flagged_facts(conn, case_id)
    cur = await conn.execute(
        "select distinct q.number from app.fact_question_links l join app.questions q on q.id = l.question_id"
        " where l.case_id = %s and l.fact_id = %s and l.status = 'confirmed' order by q.number",
        (case_id, fact_id),
    )
    numbers = [int(r[0]) for r in await cur.fetchall()]
    view = seen_on(
        on,
        (SeenItem(f.fact_id, f.available_at, f.status, f.event_date) for f in facts),
        exclude=fact_id,
    )

    def pick(items: list[SeenItem]) -> list[Entry]:
        return [_entry(by_id[i.fact_id], flagged, pack) for i in items]

    table = pack.guidelines()
    shown = [r for r in table if in_force([r], str(r["code"]), on)]
    asked = await confirmed_questions(conn, case_id)
    naming = named.naming(visit.event_date, asked, pack.date_order) if visit.kind in named.visit_kinds(pack) else []
    # the questions this entry is for (linked, or naming its day); failing any, all of the case's questions
    about = [q for q in asked if q.number in numbers or q in naming] or asked
    guidance, other = (
        [
            Guidance(code=str(r["code"]), title=r.get("title"), version_label=str(r["version_label"]), url=r.get("url"))
            for r in rows
        ]
        for rows in split_by_questions(shown, pack, [q.wording for q in about])
    )
    await guidelines.record_shown(conn, case_id, shown)
    cur = await conn.execute(
        "select body from app.consultation_notes where case_id = %s and fact_id = %s"
        " and person_id = app.current_person_id()",
        (case_id, fact_id),
    )
    note = await cur.fetchone()
    own = is_own_record(pack, visit.source)
    return Consultation(
        own_record=own,
        title=pack.term("as_seen_title"),
        entry=_entry(visit, flagged, pack),
        visible=pick(view.visible),
        later_count=len(view.later),
        later=pick(view.later),
        unknown=pick(view.unknown),
        guidance=guidance,
        other_guidance=other,
        guidance_changed=await guidelines.changed(conn, case_id, table),
        on=on,
        note=note[0] if note else None,
        question_numbers=numbers,
        named_by_numbers=[q.number for q in naming],
        seen_title=_word(pack, "seen_title") if own else None,
        unseen_title=_word(pack, "unseen_title") if own else None,
        page_marks=[
            m
            for m in [
                _mark(visit, "entry"),
                *(_mark(by_id[i.fact_id], "later") for i in view.later if by_id[i.fact_id].page_id == visit.page_id),
            ]
            if m is not None
        ],
    )


class LaterNote(BaseModel):
    fact_id: uuid.UUID
    kind: str
    page_no: int
    event_date: date | None
    available_at: date | None
    has_note: bool
    date_to_check: bool = False


class LaterNotes(BaseModel):
    notes: list[LaterNote]


@router.get("/cases/{case_id}/consultations/{fact_id}/later-notes", response_model=LaterNotes)
async def later_notes(
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    access: View,
    request: Request,
    conn: DbConn,
    on: Annotated[date | None, Query(description="The day shown (default: the visit).")] = None,
) -> LaterNotes:
    """Later entries of the same kind that arrived after the day: listed so the expert knows they exist.

    Their words are not sent (they were not in front of the clinician). Rule 3 still applies: only entries
    the person may see.
    """
    facts = await repo.visible_facts(request, conn, case_id)
    visit = next((f for f in facts if f.fact_id == fact_id), None)
    if visit is None:
        raise not_found()
    day = on or visit.event_date or visit.available_at
    if day is None:
        raise undated_entry(visit.page_no)
    later = [
        f
        for f in facts
        if f.fact_id != fact_id and f.kind == visit.kind and f.available_at is not None and f.available_at > day
    ]
    cur = await conn.execute(
        "select fact_id from app.consultation_notes where case_id = %s and person_id = app.current_person_id()",
        (case_id,),
    )
    mine = {r[0] for r in await cur.fetchall()}
    later.sort(key=lambda f: (f.available_at, f.page_no))
    return LaterNotes(
        notes=[
            LaterNote(
                fact_id=f.fact_id,
                kind=f.kind,
                page_no=f.page_no,
                event_date=f.event_date,
                available_at=f.available_at,
                has_note=f.fact_id in mine,
                date_to_check=repo.date_to_check(f),
            )
            for f in later
        ]
    )


class AvailabilityChange(BaseModel):
    available_at: date | None = None
    unknown: bool = False
    reason: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _one(self) -> AvailabilityChange:
        if self.unknown == (self.available_at is not None) or not self.reason.strip():
            raise ValueError("give a date or say it is not known, with a reason")
        return self


class AvailabilityOut(BaseModel):
    fact_id: uuid.UUID
    available_at: date | None
    unknown: bool


@router.patch("/cases/{case_id}/facts/{fact_id}/availability", response_model=AvailabilityOut)
async def change_availability(
    case_id: uuid.UUID, fact_id: uuid.UUID, body: AvailabilityChange, access: Override, conn: DbConn
) -> AvailabilityOut:
    cur = await conn.execute("select 1 from app.facts where id = %s and case_id = %s", (fact_id, case_id))
    if await cur.fetchone() is None:
        raise not_found()
    await conn.execute(
        "insert into app.availability_overrides (case_id, fact_id, available_at, unknown, reason, person_id)"
        " values (%s, %s, %s, %s, %s, app.current_person_id())",
        (case_id, fact_id, body.available_at, body.unknown, body.reason.strip()),
    )
    basis = "expert_unknown" if body.unknown else "expert_override"
    await conn.execute("select app.set_fact_availability(%s, %s, %s)", (fact_id, body.available_at, basis))
    await audit.record(conn, action="fact.availability_changed", target=f"fact:{fact_id}", case_id=case_id)
    return AvailabilityOut(fact_id=fact_id, available_at=body.available_at, unknown=body.unknown)


class NoteIn(BaseModel):
    body: str = Field(max_length=20000)


class NoteOut(BaseModel):
    fact_id: uuid.UUID
    body: str


@router.put("/cases/{case_id}/consultations/{fact_id}/note", response_model=NoteOut)
async def put_note(case_id: uuid.UUID, fact_id: uuid.UUID, body: NoteIn, access: View, conn: DbConn) -> NoteOut:
    """Add a note (`consultation.note`) or change your own; the author keeps theirs if the named expert changes."""
    cur = await conn.execute("select 1 from app.facts where id = %s and case_id = %s", (fact_id, case_id))
    if await cur.fetchone() is None:
        raise not_found()
    cur = await conn.execute(
        "select 1 from app.consultation_notes where case_id = %s and fact_id = %s"
        " and person_id = app.current_person_id()",
        (case_id, fact_id),
    )
    if await cur.fetchone() is None:
        await check_case_access(conn, case_id, "consultation.note")
        await conn.execute(
            "insert into app.consultation_notes (case_id, fact_id, body, person_id)"
            " values (%s, %s, %s, app.current_person_id())",
            (case_id, fact_id, body.body),
        )
    else:
        # An update, never an upsert: the author keeps their note without `consultation.note`.
        await conn.execute(
            "update app.consultation_notes set body = %s where case_id = %s and fact_id = %s"
            " and person_id = app.current_person_id()",
            (body.body, case_id, fact_id),
        )
    await audit.record(conn, action="consultation.noted", target=f"fact:{fact_id}", case_id=case_id)
    return NoteOut(fact_id=fact_id, body=body.body)
