"""Slice B routes: focused review (decisions 0039 and 0048), on only when the staff flag `focus_filter` is on and
the expert's choice for the case is on (`core/contracts/focus.on_for_case`); 404 otherwise.

The piles only order and name what is to be read: nothing is hidden, and reading an entry goes through the same read
log as "Mark as read", so the blind-read gate on facts (rule 3) is exactly as it was. Why an entry was raised is behind
the same read: until then its row names the searches and the expert's own words, nothing more. The responses carry ids,
page numbers and word ids, never page text (rule 6). Added to the reader router.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from psycopg.errors import CheckViolation

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.focus import (
    ROUTES,
    EntryBands,
    EntryRaise,
    accepted_terms,
    core_entries,
    current_focus_version,
    entry_bands,
    require_focus_on,
    route_runs,
    scoring_status,
    unticked_for_you_count,
    version_settings,
)
from app.core.contracts.pipeline import EntryPointMissing
from app.core.contracts.record_entries import checked_date_entries
from app.core.errors import ApiError
from app.core.http import CurrentScope, DbConn
from app.core.packs import MergedPack, PackError, PackLibrary
from app.features.reader import focus_spot_check, focus_words, repo
from app.features.reader.focus_schemas import (
    AddWordIn,
    AddWordOut,
    ApplyWordsIn,
    EntryReadIn,
    EntryReadOut,
    FocusSearchesOut,
    FocusSearchOut,
    FocusSpotCheckOut,
    FocusTermOut,
    MatchedOut,
    NextEntryOut,
    Pile,
    PileEntry,
    PileList,
    RaiseOut,
    SpotAnswerIn,
    SpotAnswerOut,
    SpotEntry,
)
from app.features.reader.reading_order import PlacedEntry, ReadingOrder, entries_moved, reading_order
from app.features.reader.router import router

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Read = Annotated[CaseAccess, Depends(require_case_access("page.read"))]
SpotCheck = Annotated[CaseAccess, Depends(require_case_access("focus.spot_check"))]
# Declared after the access parameter, so the access check answers first (a refused person gets 403, an outsider
# 404) and only someone allowed in meets the focus gate (404 while focused review is off for the case).
On = Annotated[None, Depends(require_focus_on)]


def _not_found() -> ApiError:
    return ApiError("not_found", "We couldn't find that.", 404)


@router.get("/entries", response_model=PileList, response_model_exclude_unset=True)
async def list_piles(
    request: Request,
    case_id: uuid.UUID,
    access: View,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    pile: Pile | None = None,
    core: bool = False,
    entry_id: uuid.UUID | None = None,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> PileList:
    """One pile in the order it is to be read or, with `core`, the must-read core whatever the pile, in page order with
    how much of it is read (`reading_order`).
    With `entry_id`, that entry alone (none when it is not in the list asked for), with the same reasons and locks."""
    order = await reading_order(conn, case_id)
    terms = [FocusTermOut(id=t.id, term=t.term) for t in await accepted_terms(conn, case_id)]
    listed = order.in_core() if core else order.in_pile(pile) if pile else order.by_page()
    if core and pile:
        listed = [e for e in listed if e.band == pile]
    if entry_id is not None:
        listed = [e for e in listed if e.entry_id == entry_id]
    shown = listed[cursor : cursor + limit]
    more = cursor + limit < len(listed)
    entries = await _pile_entries(request, conn, case_id, scope.person_id, order, shown)
    only_when: dict[str, Any] = {}  # left out of the answer when they do not apply
    if core:
        all_core = await _entry_rows(conn, case_id, scope.person_id, list(order.core))
        only_when = {"core_total": len(order.core), "core_read": sum(1 for e in all_core.values() if e["read"])}
    if unticked := await unticked_for_you_count(conn, case_id):
        only_when["unticked_for_you"] = unticked
    if order.updating:
        only_when["updating"] = True
    return PileList(
        status=order.status,
        focus_version=order.version,
        counts=order.counts,
        terms=terms,
        entries=entries,
        next_cursor=cursor + limit if more else None,
        **only_when,
    )


@router.get("/entries/next", response_model=NextEntryOut)
async def next_entry(
    request: Request,
    case_id: uuid.UUID,
    access: View,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    after: uuid.UUID | None = None,
) -> NextEntryOut:
    """The first entry the person asking has not read, going on from `after` in the order the lists are sent in."""
    order = await reading_order(conn, case_id)
    ahead = order.going_on_from(after)
    rows = await _entry_rows(conn, case_id, scope.person_id, [e.entry_id for e in ahead])
    unread = next((e for e in ahead if e.entry_id in rows and not rows[e.entry_id]["read"]), None)
    found = await _pile_entries(request, conn, case_id, scope.person_id, order, [unread]) if unread else []
    return NextEntryOut(status=order.status, entry=found[0] if found else None)


async def _pile_entries(
    request: Request,
    conn: DbConn,
    case_id: uuid.UUID,
    person_id: uuid.UUID,
    order: ReadingOrder,
    shown: list[PlacedEntry],
) -> list[PileEntry]:
    """The entries as they are sent: reasons and word ids only for those the person asking has read (rule 3)."""
    meta = await _entry_rows(conn, case_id, person_id, [e.entry_id for e in shown])
    page_nos = await _page_numbers(conn, case_id, {m.page_id for e in shown for m in e.matched})
    pack = await _case_pack(request, conn, case_id) if any(e.raises for e in shown) else None
    return [
        PileEntry(
            id=e.entry_id,
            kind=row["kind"],
            event_date=row["event_date"],
            date_basis=row["date_basis"],
            band=e.band,
            first_page=row["page"],
            last_page=row["page"],
            read=row["read"],
            matched=[
                MatchedOut(
                    term_id=m.term_id,
                    page_no=page_nos[m.page_id],
                    word_ids=list(m.word_ids) if row["open"] else [],
                )
                for m in e.matched
                if m.page_id in page_nos
            ],
            core=e.core_reason is not None,
            core_reason=e.core_reason,
            routes=list(dict.fromkeys(r.route for r in e.raises)),
            locked=not row["open"],
            raises=_reasons(e.raises, pack, read=row["open"]),
        )
        for e in shown
        if (row := meta.get(e.entry_id)) is not None
    ]


@router.get("/focus/searches", response_model=FocusSearchesOut, response_model_exclude_unset=True)
async def list_searches(case_id: uuid.UUID, access: View, _on: On, conn: DbConn) -> FocusSearchesOut:
    """How each search the current version froze went; one with no run recorded yet is `not_finished`, never left out.
    A version confirmed before runs were recorded lists none, so nothing untrue is said of it. `moved` counts the
    entries a new sort put in another group than the last one; it is left out when there is nothing to compare."""
    current = await current_focus_version(conn, case_id)
    settings = await version_settings(conn, case_id, current.version) if current else None
    if current is None or settings is None:
        return FocusSearchesOut(focus_version=None, searches=[])
    runs = {run.route: run for run in await route_runs(conn, case_id, current.version)}
    recorded = settings.rule_set > 1 or bool(runs)
    searches = [
        FocusSearchOut(
            route=route,
            status=_outcome(run.status, frozen=route in settings.routes) if run else "not_finished",
            considered=run.considered if run else 0,
            raised=run.raised if run else 0,
            not_covered=run.not_covered if run else 0,
        )
        for route in ROUTES
        for run in [runs.get(route)]
        if run or (recorded and route in settings.routes)
    ]
    out = FocusSearchesOut(focus_version=current.version, searches=searches)
    if (moved := await entries_moved(conn, case_id, current)) is not None:
        out.moved = moved
    return out


def _outcome(status: str, *, frozen: bool) -> Any:
    """A run recorded `off` for a search the version froze had nothing to look for: it was not switched off. The report
    says the same (`report/scope_facts`)."""
    return "nothing" if status == "off" and frozen else status


async def _case_pack(request: Request, conn: DbConn, case_id: uuid.UUID) -> MergedPack | None:
    """The case's packs, for the names of the reasons; None when they are not loaded, so the list still opens."""
    library: PackLibrary = request.app.state.packs
    codes = await repo.case_codes(conn, case_id)
    try:
        return None if codes is None else library.for_case(codes)
    except PackError:
        return None


def _reasons(raised: Sequence[EntryRaise], pack: MergedPack | None, *, read: bool) -> list[RaiseOut]:
    """Why the searches raised the entry: nothing until the person asking has read its page (rule 3)."""
    if not read:
        return []
    return [
        RaiseOut(
            route=r.route,
            reason_key=r.reason_key,
            label=pack.focus_reason_label(r.reason_key) if pack and r.reason_key else None,
            mention=r.mention,
            term_id=r.term_id,
            word_ids=list(r.word_ids),
        )
        for r in raised
    ]


async def _entry_rows(
    conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID, entry_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    cur = await conn.execute(
        "select e.id, e.kind, e.event_date, p.bundle_page_no, e.date_basis,"
        " exists (select 1 from app.page_reads r where r.case_id = %s and r.page_id = p.id and r.person_id = %s),"
        " p.id in (select app.current_read_page_ids(%s, %s))"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and e.id = any(%s)",
        (case_id, person_id, case_id, person_id, case_id, entry_ids),
    )
    found = {
        row[0]: {
            "kind": row[1],
            "event_date": row[2],
            "page": row[3],
            "date_basis": row[4],
            "read": bool(row[5]),  # at any time: what the counts go by
            "open": bool(row[6]),  # the picture its words come from now: what shows them (rule 3)
        }
        for row in await cur.fetchall()
    }
    for entry_id in await checked_date_entries(conn, case_id, list(found)):
        found[entry_id]["date_basis"] = None  # the expert has checked what gives the date
    return found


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
    version = await repo.picture_version(conn, case_id, page_id)
    # Nobody reads a page whose present picture they were never sent (rule 3); an earlier read may still stand.
    if version is None or not await repo.was_served(conn, page_id, scope.person_id, version.id):
        if await repo.has_read_before(conn, case_id, page_id, scope.person_id, version):
            return EntryReadOut(entry_id=entry_id, pages_read=[], read=True)
        raise ApiError("not_seen", "Please open the page before saying you have read it.", 409)
    added = await repo.record_read_once(
        conn, case_id, page_id, scope.person_id, body.dwell_seconds, via="entry", version=version.id
    )
    return EntryReadOut(entry_id=entry_id, pages_read=[page_no] if added else [], read=True)


# The spot check ------------------------------------------------------------------------------------------------

Cursor = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]


async def _spot_view(
    conn: DbConn,
    case_id: uuid.UUID,
    person_id: uuid.UUID,
    version: int | None,
    draw: dict[str, Any] | None,
    cursor: int,
    limit: int,
) -> FocusSpotCheckOut:
    """One part of the draw, in page order; what is said of the check (answered, the counts) is about all of it."""
    if draw is None:
        return FocusSpotCheckOut(
            drawn=False, answered=False, focus_version=version, entries=[], sample_size=focus_spot_check.SAMPLE_SIZE
        )
    answers: dict[str, str] = draw["answers"]
    rows = await focus_spot_check.entries(conn, case_id, draw["entry_ids"], person_id)
    entries = [
        SpotEntry(
            id=r["id"],
            kind=r["kind"],
            event_date=r["event_date"],
            date_basis=r["date_basis"],
            first_page=r["page"],
            last_page=r["page"],
            answer=answers.get(str(r["id"])),  # type: ignore[arg-type]
            read=r["read"],
        )
        for r in rows[cursor : cursor + limit]
    ]
    return FocusSpotCheckOut(
        drawn=True,
        answered=_finished(draw),
        focus_version=version,
        entries=entries,
        sample_size=focus_spot_check.own_size(draw),
        intended_size=await focus_spot_check.intended_size(conn, case_id, version, draw),
        drawn_size=len(draw["entry_ids"]),
        answered_count=len(answers),
        waiting_words=_waiting(draw),
        next_cursor=cursor + limit if cursor + limit < len(rows) else None,
    )


def _finished(draw: dict[str, Any]) -> bool:
    """Every drawn entry has an answer. One that is gone and still to be replaced has none, so it is not finished."""
    return all(str(i) in draw["answers"] for i in draw["entry_ids"])


def _waiting(draw: dict[str, Any]) -> list[str]:
    return [] if draw["words_applied"] else draw["words"]


async def _pile_to_draw_from(conn: DbConn, case_id: uuid.UUID, bands: EntryBands) -> list[uuid.UUID]:
    """The entries no search raised, without the must-read core: those are read in full, not sampled."""
    core = {c.entry_id for c in await core_entries(conn, case_id, bands.version)}
    return [r.entry_id for r in bands.rows if r.band == "none" and r.entry_id not in core]


async def _current_draw(conn: DbConn, case_id: uuid.UUID, bands: EntryBands) -> dict[str, Any] | None:
    """The version's draw with any entry that is gone or set aside replaced (so the screen and the report agree).
    While the records are sorted again, or that failed, the draw is left as it is: the pile is not settled."""
    if bands.focus_version_id is None:
        return None
    draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)
    if draw is None or await scoring_status(conn, case_id) != "ready":
        return draw
    pile = await _pile_to_draw_from(conn, case_id, bands)
    return await focus_spot_check.keep_drawable(conn, case_id, draw, pile)


@router.get("/focus/spot-check", response_model=FocusSpotCheckOut, response_model_exclude_unset=True)
async def read_spot_check(
    case_id: uuid.UUID,
    access: View,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    cursor: Cursor = 0,
    limit: Limit = 100,
) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    draw = await _current_draw(conn, case_id, bands)
    return await _spot_view(conn, case_id, scope.person_id, bands.version, draw, cursor, limit)


@router.post("/focus/spot-check", response_model=FocusSpotCheckOut, response_model_exclude_unset=True)
async def draw_spot_check(
    case_id: uuid.UUID,
    access: SpotCheck,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    cursor: Cursor = 0,
    limit: Limit = 100,
) -> FocusSpotCheckOut:
    bands = await entry_bands(conn, case_id)
    # `ready` means the newest sort finished and every search the version froze has a run record (decision 0048).
    if bands.focus_version_id is None or not bands.rows or await scoring_status(conn, case_id) != "ready":
        raise ApiError("not_ready", "The records have not been sorted yet.", 409)
    if await repo.unsorted_entries(conn, case_id, bands.focus_version_id):  # the draw waits, so it can include them
        raise ApiError("not_ready", "The records have not all been sorted yet.", 409)
    if await focus_spot_check.find(conn, case_id, bands.focus_version_id) is None:
        pile = await _pile_to_draw_from(conn, case_id, bands)
        await focus_spot_check.create(conn, case_id, bands.focus_version_id, scope.person_id, pile)
    draw = await _current_draw(conn, case_id, bands)
    return await _spot_view(conn, case_id, scope.person_id, bands.version, draw, cursor, limit)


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
    cursor: Cursor = 0,
    limit: Limit = 100,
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
    view = await _spot_view(conn, case_id, scope.person_id, bands.version, draw, cursor, limit)
    offer = body.answer == "relevant" and focus_words.can_add_focus_word()
    return SpotAnswerOut(**view.model_dump(), offer_add_word=offer)


def _setup_adds_words() -> focus_words.AddFocusWord:
    try:
        return focus_words.add_focus_word_entry.get()
    except EntryPointMissing:
        raise ApiError("not_available", "Adding a word is not available yet.", 503) from None


async def _draw_to_change(conn: DbConn, case_id: uuid.UUID) -> tuple[int, dict[str, Any]]:
    """The current version and its draw, held for this request; 404 with no draw, 409 once its words were applied."""
    bands = await entry_bands(conn, case_id)
    draw = await _current_draw(conn, case_id, bands)
    if bands.version is None or draw is None:
        raise _not_found()
    draw = await focus_spot_check.lock(conn, draw["id"])
    if draw["words_applied"]:
        raise ApiError("conflict", "The words from this check have already been added.", 409)
    return bands.version, draw


@router.post("/focus/spot-check/add-word", response_model=AddWordOut)
async def add_word(case_id: uuid.UUID, body: AddWordIn, access: SpotCheck, _on: On, conn: DbConn) -> AddWordOut:
    """Keep a word until the check is finished; nothing is sorted again yet (`apply_words`)."""
    term = body.term.strip()
    if not term:
        raise ApiError("invalid", "Please type a word.", 422)
    if len(term) > focus_spot_check.MAX_WORD_LENGTH:
        longest = focus_spot_check.MAX_WORD_LENGTH
        raise ApiError("invalid", f"Please keep the word or phrase to {longest} characters or fewer.", 422)
    _setup_adds_words()  # no use collecting a word nobody can add
    version, draw = await _draw_to_change(conn, case_id)
    words: list[str] = draw["words"]
    if term.casefold() not in {w.casefold() for w in words}:
        if len(words) >= focus_spot_check.MAX_WORDS:
            raise ApiError("invalid", "That is as many words as one check can add.", 422)
        await focus_spot_check.add_word(conn, draw["id"], term)
        words = [*words, term]
    return AddWordOut(focus_version=version, waiting_words=words)


@router.post("/focus/spot-check/apply-words", response_model=AddWordOut)
async def apply_words(
    case_id: uuid.UUID,
    access: SpotCheck,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    body: ApplyWordsIn,
) -> AddWordOut:
    """Hand every collected word to setup at once, when the check is finished: one new version, one sort, one fresh
    draw. The finished check and its answers stay on record. The new version confirms the issues as they stand, so
    setup compares them with what the expert was shown (`seen`) and refuses (409 `focus_changed`) when they differ;
    then the words go on waiting."""
    _, draw = await _draw_to_change(conn, case_id)
    if not _finished(draw):
        raise ApiError("not_finished", "Please answer every record in this check first.", 409)
    if not draw["words"]:
        raise ApiError("no_words", "There are no words to add.", 409)
    add = _setup_adds_words()
    version = await add(conn, case_id, scope.person_id, tuple(draw["words"]), seen=body.seen)
    await focus_spot_check.words_applied(conn, draw["id"])
    return AddWordOut(focus_version=version, waiting_words=[])
