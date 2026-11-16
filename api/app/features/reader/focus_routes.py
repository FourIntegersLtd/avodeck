"""Slice B routes: focused review (decision 0039), behind the flag `focus_filter` (404 while it is off).

The piles only order and name what is to be read: nothing is hidden, and reading an entry goes through the same read
log as "Mark as read", so the blind-read gate on facts (rule 3) is exactly as it was. The responses carry ids, page
numbers and word ids, never page text (rule 6). Added to the reader router.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import Depends, Query

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.focus import accepted_terms, entry_bands, scoring_status
from app.core.contracts.pipeline import EntryPointMissing
from app.core.errors import ApiError
from app.core.flags import require_flag
from app.core.http import CurrentScope, DbConn
from app.features.reader import focus_spot_check, focus_words, repo
from app.features.reader.focus_schemas import (
    AddWordIn,
    AddWordOut,
    EntryReadIn,
    EntryReadOut,
    FocusSpotCheckOut,
    FocusTermOut,
    MatchedOut,
    Pile,
    PileEntry,
    PileList,
    SpotAnswerIn,
    SpotAnswerOut,
    SpotEntry,
)
from app.features.reader.router import router

FLAG = "focus_filter"
View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Read = Annotated[CaseAccess, Depends(require_case_access("page.read"))]
SpotCheck = Annotated[CaseAccess, Depends(require_case_access("focus.spot_check"))]
Flagged = [Depends(require_flag(FLAG))]


def _not_found() -> ApiError:
    return ApiError("not_found", "We couldn't find that.", 404)


@router.get("/entries", response_model=PileList, dependencies=Flagged)
async def list_piles(
    case_id: uuid.UUID,
    access: View,
    conn: DbConn,
    scope: CurrentScope,
    pile: Pile | None = None,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> PileList:
    status = await scoring_status(conn, case_id)
    bands = await entry_bands(conn, case_id)
    terms = [FocusTermOut(id=t.id, term=t.term) for t in await accepted_terms(conn, case_id)]
    rows = bands.rows if status == "ready" else []  # until the sorting is ready the reader shows page order
    if pile is not None:
        rows = sorted((r for r in rows if r.band == pile), key=lambda r: -r.score)  # stable: page order inside a score
    shown = rows[cursor : cursor + limit]
    more = cursor + limit < len(rows)
    meta = await _entry_rows(conn, case_id, scope.person_id, [r.entry_id for r in shown])
    page_nos = await _page_numbers(conn, case_id, {m.page_id for r in shown for m in r.matched})
    entries = [
        PileEntry(
            id=r.entry_id,
            kind=meta[r.entry_id]["kind"],
            event_date=meta[r.entry_id]["event_date"],
            band=r.band,  # type: ignore[arg-type]
            first_page=meta[r.entry_id]["page"],
            last_page=meta[r.entry_id]["page"],
            read=meta[r.entry_id]["read"],
            matched=[
                MatchedOut(term_id=m.term_id, page_no=page_nos[m.page_id], word_ids=list(m.word_ids))
                for m in r.matched
                if m.page_id in page_nos
            ],
        )
        for r in shown
        if r.entry_id in meta
    ]
    return PileList(
        status=status,
        focus_version=bands.version,
        counts=bands.counts,
        terms=terms,
        entries=entries,
        next_cursor=cursor + limit if more else None,
    )


async def _entry_rows(
    conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID, entry_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    cur = await conn.execute(
        "select e.id, e.kind, e.event_date, p.bundle_page_no,"
        " exists (select 1 from app.page_reads r where r.page_id = p.id and r.person_id = %s)"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and e.id = any(%s)",
        (person_id, case_id, entry_ids),
    )
    return {
        row[0]: {"kind": row[1], "event_date": row[2], "page": row[3], "read": bool(row[4])}
        for row in await cur.fetchall()
    }


async def _page_numbers(conn: DbConn, case_id: uuid.UUID, page_ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    cur = await conn.execute(
        "select id, bundle_page_no from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and id = any(%s)",
        (case_id, list(page_ids)),
    )
    return {row[0]: row[1] for row in await cur.fetchall()}


@router.post("/entries/{entry_id}/read", response_model=EntryReadOut, dependencies=Flagged)
async def read_entry(
    case_id: uuid.UUID, entry_id: uuid.UUID, body: EntryReadIn, access: Read, conn: DbConn, scope: CurrentScope
) -> EntryReadOut:
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.unreadable, p.image_path from app.record_entries e"
        " join app.pages p on p.id = e.page_id"
        " where e.id = %s and e.bundle_id = (select bundle_id from app.cases where id = %s)",
        (entry_id, case_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise _not_found()
    page_id, page_no, unreadable, image_path = row
    if unreadable and image_path is None:  # lost to the parser: no picture, so it cannot have been seen
        raise ApiError("conflict", "This page has no picture to read yet.", 409)
    if await repo.has_read(conn, case_id, page_no, scope.person_id):
        return EntryReadOut(entry_id=entry_id, pages_read=[], read=True)
    await repo.record_read(conn, case_id, page_id, scope.person_id, body.dwell_seconds)
    return EntryReadOut(entry_id=entry_id, pages_read=[page_no], read=True)


# The spot check ------------------------------------------------------------------------------------------------


async def _spot_view(
    conn: DbConn, case_id: uuid.UUID, version: int | None, draw: dict[str, Any] | None
) -> FocusSpotCheckOut:
    if draw is None:
        return FocusSpotCheckOut(drawn=False, answered=False, focus_version=version, entries=[])
    answers: dict[str, str] = draw["answers"]
    rows = await focus_spot_check.entries(conn, case_id, draw["entry_ids"])
    entries = [
        SpotEntry(
            id=r["id"],
            kind=r["kind"],
            event_date=r["event_date"],
            first_page=r["page"],
            last_page=r["page"],
            answer=answers.get(str(r["id"])),  # type: ignore[arg-type]
        )
        for r in rows
    ]
    return FocusSpotCheckOut(
        drawn=True, answered=all(e.answer is not None for e in entries), focus_version=version, entries=entries
    )


@router.get("/focus/spot-check", response_model=FocusSpotCheckOut, dependencies=Flagged)
async def read_spot_check(case_id: uuid.UUID, access: View, conn: DbConn) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    draw = (
        None if bands.focus_version_id is None else await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    )
    return await _spot_view(conn, case_id, bands.version, draw)


@router.post("/focus/spot-check", response_model=FocusSpotCheckOut, dependencies=Flagged)
async def draw_spot_check(
    case_id: uuid.UUID, access: SpotCheck, conn: DbConn, scope: CurrentScope
) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    if bands.focus_version_id is None or not bands.rows:
        raise ApiError("not_ready", "The records have not been sorted yet.", 409)
    draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    if draw is None:
        none_pile = [r.entry_id for r in bands.rows if r.band == "none"]
        await focus_spot_check.create(conn, case_id, bands.focus_version_id, scope.person_id, none_pile)
        draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    return await _spot_view(conn, case_id, bands.version, draw)


@router.put("/focus/spot-check/answers/{entry_id}", response_model=SpotAnswerOut, dependencies=Flagged)
async def answer_spot_check(
    case_id: uuid.UUID, entry_id: uuid.UUID, body: SpotAnswerIn, access: SpotCheck, conn: DbConn
) -> SpotAnswerOut:
    bands = await entry_bands(conn, case_id)
    draw = (
        None if bands.focus_version_id is None else await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    )
    if draw is None or entry_id not in draw["entry_ids"]:
        raise _not_found()
    given = draw["answers"].get(str(entry_id))
    if given is None:
        await focus_spot_check.record_answer(conn, draw["id"], entry_id, body.answer)
        draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)  # type: ignore[arg-type]
    elif given != body.answer:
        raise ApiError("conflict", "That answer has been given and is kept as it was.", 409)
    view = await _spot_view(conn, case_id, bands.version, draw)
    return SpotAnswerOut(**view.model_dump(), offer_add_word=body.answer == "relevant")


@router.post("/focus/spot-check/add-word", response_model=AddWordOut, dependencies=Flagged)
async def add_word(
    case_id: uuid.UUID, body: AddWordIn, access: SpotCheck, conn: DbConn, scope: CurrentScope
) -> AddWordOut:
    term = body.term.strip()
    if not term:
        raise ApiError("invalid", "Please type a word.", 422)
    try:
        add = focus_words.add_focus_word_entry.get()
    except EntryPointMissing:
        raise ApiError("not_available", "Adding a word is not available yet.", 503) from None
    return AddWordOut(focus_version=await add(conn, case_id, scope.person_id, term))
