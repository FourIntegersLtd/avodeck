"""Slice B routes: focused review (decision 0039), on only when the staff flag `focus_filter` is on and
the expert's choice for the case is on (`core/contracts/focus.on_for_case`); 404 otherwise.

The piles only order and name what is to be read: nothing is hidden, and reading an entry goes through the same read
log as "Mark as read", so the blind-read gate on facts (rule 3) is exactly as it was. The responses carry ids, page
numbers and word ids, never page text (rule 6). Added to the reader router.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import Depends, Query
from psycopg.errors import CheckViolation

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.focus import EntryBands, accepted_terms, entry_bands, require_focus_on, scoring_status
from app.core.contracts.pipeline import EntryPointMissing
from app.core.errors import ApiError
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

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Read = Annotated[CaseAccess, Depends(require_case_access("page.read"))]
SpotCheck = Annotated[CaseAccess, Depends(require_case_access("focus.spot_check"))]
# Declared after the access parameter, so the access check answers first (a refused person gets 403, an outsider
# 404) and only someone allowed in meets the focus gate (404 while focused review is off for the case).
On = Annotated[None, Depends(require_focus_on)]


def _not_found() -> ApiError:
    return ApiError("not_found", "We couldn't find that.", 404)


@router.get("/entries", response_model=PileList)
async def list_piles(
    case_id: uuid.UUID,
    access: View,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    pile: Pile | None = None,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> PileList:
    status: str = await scoring_status(conn, case_id)
    bands = await entry_bands(conn, case_id)
    terms = [FocusTermOut(id=t.id, term=t.term) for t in await accepted_terms(conn, case_id)]
    waiting: list[uuid.UUID] = []
    if status == "ready" and bands.focus_version_id is not None:
        waiting = await repo.unsorted_entries(conn, case_id, bands.focus_version_id)
        if waiting:
            status = "partial"  # some entries have no score yet: they are shown as their own group, never in no pile
    ready = status in ("ready", "partial")  # until the sorting is ready the reader shows page order
    scored = [r for r in bands.rows if pile is None or r.band == pile] if ready else []
    if pile is not None:
        scored.sort(key=lambda r: -r.score)  # stable: page order inside a score
    listed: list[tuple[uuid.UUID, str, tuple[Any, ...]]] = [(r.entry_id, r.band, r.matched) for r in scored]
    if ready and pile in (None, "unsorted"):
        listed += [(entry_id, "unsorted", ()) for entry_id in waiting]
    shown = listed[cursor : cursor + limit]
    more = cursor + limit < len(listed)
    meta = await _entry_rows(conn, case_id, scope.person_id, [entry_id for entry_id, _, _ in shown])
    page_nos = await _page_numbers(conn, case_id, {m.page_id for _, _, matched in shown for m in matched})
    entries = [
        PileEntry(
            id=entry_id,
            kind=meta[entry_id]["kind"],
            event_date=meta[entry_id]["event_date"],
            band=band,  # type: ignore[arg-type]
            first_page=meta[entry_id]["page"],
            last_page=meta[entry_id]["page"],
            read=meta[entry_id]["read"],
            matched=[
                MatchedOut(term_id=m.term_id, page_no=page_nos[m.page_id], word_ids=list(m.word_ids))
                for m in matched
                if m.page_id in page_nos
            ],
        )
        for entry_id, band, matched in shown
        if entry_id in meta
    ]
    return PileList(
        status=status,  # type: ignore[arg-type]
        focus_version=bands.version,
        counts={**bands.counts, "unsorted": len(waiting)},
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


@router.post("/entries/{entry_id}/read", response_model=EntryReadOut)
async def read_entry(
    case_id: uuid.UUID, entry_id: uuid.UUID, body: EntryReadIn, access: Read, _on: On, conn: DbConn, scope: CurrentScope
) -> EntryReadOut:
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.unreadable, p.image_path from app.record_entries e"
        " join app.pages p on p.id = e.page_id"
        " where e.id = %s and e.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined",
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
    if not await repo.was_served(conn, page_id, scope.person_id):  # nobody reads a page they never opened (rule 3)
        raise ApiError("not_seen", "Please open the page before saying you have read it.", 409)
    added = await repo.record_read_once(conn, case_id, page_id, scope.person_id, body.dwell_seconds, via="entry")
    return EntryReadOut(entry_id=entry_id, pages_read=[page_no] if added else [], read=True)


# The spot check ------------------------------------------------------------------------------------------------


async def _spot_view(
    conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID, version: int | None, draw: dict[str, Any] | None
) -> FocusSpotCheckOut:
    if draw is None:
        return FocusSpotCheckOut(drawn=False, answered=False, focus_version=version, entries=[])
    answers: dict[str, str] = draw["answers"]
    rows = await focus_spot_check.entries(conn, case_id, draw["entry_ids"], person_id)
    listed = {r["id"] for r in rows}
    waiting_for_a_replacement = any(i not in listed and str(i) not in answers for i in draw["entry_ids"])
    entries = [
        SpotEntry(
            id=r["id"],
            kind=r["kind"],
            event_date=r["event_date"],
            first_page=r["page"],
            last_page=r["page"],
            answer=answers.get(str(r["id"])),  # type: ignore[arg-type]
            read=r["read"],
        )
        for r in rows
    ]
    return FocusSpotCheckOut(
        drawn=True,
        answered=not waiting_for_a_replacement and all(e.answer is not None for e in entries),
        focus_version=version,
        entries=entries,
        intended_size=await focus_spot_check.intended_size(conn, case_id, version),
        drawn_size=len(draw["entry_ids"]),
    )


async def _current_draw(conn: DbConn, case_id: uuid.UUID, bands: EntryBands) -> dict[str, Any] | None:
    """The version's draw with any entry that is gone or set aside replaced (so the screen and the report agree)."""
    if bands.focus_version_id is None:
        return None
    draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    if draw is None:
        return None
    none_pile = [r.entry_id for r in bands.rows if r.band == "none"]
    return await focus_spot_check.keep_drawable(conn, case_id, draw, none_pile)


@router.get("/focus/spot-check", response_model=FocusSpotCheckOut, response_model_exclude_unset=True)
async def read_spot_check(
    case_id: uuid.UUID, access: View, _on: On, conn: DbConn, scope: CurrentScope
) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    draw = await _current_draw(conn, case_id, bands)
    return await _spot_view(conn, case_id, scope.person_id, bands.version, draw)


@router.post("/focus/spot-check", response_model=FocusSpotCheckOut, response_model_exclude_unset=True)
async def draw_spot_check(
    case_id: uuid.UUID, access: SpotCheck, _on: On, conn: DbConn, scope: CurrentScope
) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    if bands.focus_version_id is None or not bands.rows:
        raise ApiError("not_ready", "The records have not been sorted yet.", 409)
    if await repo.unsorted_entries(conn, case_id, bands.focus_version_id):  # the draw waits, so it can include them
        raise ApiError("not_ready", "The records have not all been sorted yet.", 409)
    draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    if draw is None:
        none_pile = [r.entry_id for r in bands.rows if r.band == "none"]
        await focus_spot_check.create(conn, case_id, bands.focus_version_id, scope.person_id, none_pile)
        draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    draw = await _current_draw(conn, case_id, bands)
    return await _spot_view(conn, case_id, scope.person_id, bands.version, draw)


@router.put(
    "/focus/spot-check/answers/{entry_id}",
    response_model=SpotAnswerOut,
    response_model_exclude_unset=True,
)
async def answer_spot_check(
    case_id: uuid.UUID,
    entry_id: uuid.UUID,
    body: SpotAnswerIn,
    access: SpotCheck,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
) -> SpotAnswerOut:
    bands = await entry_bands(conn, case_id)
    draw = await _current_draw(conn, case_id, bands)
    if draw is None or entry_id not in draw["entry_ids"]:
        raise _not_found()
    given = draw["answers"].get(str(entry_id))
    if given is None:
        drawn = await focus_spot_check.entries(conn, case_id, [entry_id], scope.person_id)
        if not drawn or not drawn[0]["read"]:  # an entry is judged only by someone who has read its page
            raise ApiError("not_read", "Please read the page before answering.", 409)
        try:
            await focus_spot_check.record_answer(conn, draw["id"], entry_id, body.answer)
        except CheckViolation:  # another answer landed at the same moment: the first one is kept
            raise ApiError("conflict", "That answer has been given and is kept as it was.", 409) from None
        draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)  # type: ignore[arg-type]
    elif given != body.answer:
        raise ApiError("conflict", "That answer has been given and is kept as it was.", 409)
    view = await _spot_view(conn, case_id, scope.person_id, bands.version, draw)
    offer = body.answer == "relevant" and focus_words.can_add_focus_word()
    return SpotAnswerOut(**view.model_dump(), offer_add_word=offer)


@router.post("/focus/spot-check/add-word", response_model=AddWordOut)
async def add_word(
    case_id: uuid.UUID, body: AddWordIn, access: SpotCheck, _on: On, conn: DbConn, scope: CurrentScope
) -> AddWordOut:
    term = body.term.strip()
    if not term:
        raise ApiError("invalid", "Please type a word.", 422)
    try:
        add = focus_words.add_focus_word_entry.get()
    except EntryPointMissing:
        raise ApiError("not_available", "Adding a word is not available yet.", 503) from None
    return AddWordOut(focus_version=await add(conn, case_id, scope.person_id, term))
