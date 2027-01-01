"""Slice B routes: focused review (decisions 0039 and 0048), on only when the staff flag `focus_filter` is on and
the expert's choice for the case is on (`core/contracts/focus.on_for_case`); 404 otherwise.

The two lists only order what is to be read: nothing is hidden, and reading an entry goes through the same read log as
"Mark as read", so the blind-read gate on facts (rule 3) is exactly as it was. Until the person asking has read a
page's current picture, an entry on it says only where it is, which list it is in, its level and that it is unread
(seventh review C.1); everything else waits for the read. The responses carry ids, page numbers and word ids, never
page text (rule 6). Added to the reader router.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, cast

from fastapi import Depends, Query, Request
from psycopg.errors import CheckViolation

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.focus import (
    ROUTES,
    AcceptedTerm,
    Assessment,
    EntryBands,
    EntryRaise,
    accepted_terms,
    core_entries,
    current_focus_version,
    entry_assessments,
    entry_bands,
    focus_issues,
    require_focus_on,
    route_runs,
    scoring_status,
    term_strengths,
    unticked_for_you_count,
    version_settings,
)
from app.core.contracts.pipeline import EntryPointMissing
from app.core.contracts.reading import PageReadLog
from app.core.contracts.record_entries import checked_date_entries
from app.core.contracts.review_obligations import PageObligation, ledger_state, page_obligations, sign_off_counts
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
    EvidenceOut,
    FocusSearchesOut,
    FocusSearchOut,
    FocusSpotCheckOut,
    GradeOut,
    IssueLinkOut,
    MatchedOut,
    NextEntryOut,
    ObligationOrigin,
    ObligationOut,
    PileEntry,
    PileList,
    RaiseOut,
    ReadingLeftOut,
    ReadingList,
    SpotAnswerIn,
    SpotAnswerOut,
    SpotEntry,
)
from app.features.reader.reading_order import PlacedEntry, reading_order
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
    which: Annotated[ReadingList | None, Query(alias="list")] = None,
    entry_id: uuid.UUID | None = None,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> PileList:
    """The entries in the order they are to be read, or one of the two lists (`reading_order`). With `entry_id`, that
    entry alone (none when it is not in the list asked for), with the same locks. No filter picks entries by why they
    are listed."""
    order = await reading_order(conn, case_id)
    listed = order.in_list(which) if which else list(order.entries)
    if entry_id is not None:
        listed = [e for e in listed if e.id == entry_id]
    entries = await _pile_entries(request, conn, case_id, scope.person_id, listed[cursor : cursor + limit])
    only_when: dict[str, Any] = {}  # left out of the answer when they do not apply
    if unticked := await unticked_for_you_count(conn, case_id):
        only_when["unticked_for_you"] = unticked
    if order.updating:
        only_when["updating"] = True
    if order.checking:
        only_when["checking"] = True
    return PileList(
        status=order.status,
        focus_version=order.version,
        counts=order.counts,
        entries=entries,
        next_cursor=cursor + limit if cursor + limit < len(listed) else None,
        **only_when,
    )


@router.get("/entries/next", response_model=NextEntryOut, response_model_exclude_unset=True)
async def next_entry(
    request: Request,
    case_id: uuid.UUID,
    access: View,
    _on: On,
    conn: DbConn,
    scope: CurrentScope,
    after: uuid.UUID | None = None,
) -> NextEntryOut:
    """The first entry the person asking has not read (or, for the named expert, still has to read), going on from
    `after` in the order the lists are sent in."""
    order = await reading_order(conn, case_id)
    read = await _read_pages(request, conn, case_id, scope.person_id)
    mine = await _is_named_expert(conn, case_id, scope.person_id)
    unread = next((e for e in order.going_on_from(after) if e.page_id not in read or (mine and e.to_read)), None)
    found = await _pile_entries(request, conn, case_id, scope.person_id, [unread]) if unread else []
    return NextEntryOut(status=order.status, entry=found[0] if found else None)


@router.get("/reading-left", response_model=ReadingLeftOut, response_model_exclude_unset=True)
async def reading_left(case_id: uuid.UUID, access: View, _on: On, conn: DbConn) -> ReadingLeftOut:
    """What the named expert has still to read before signing: counts by origin of pages read, and only the numbers of
    those still open (seventh review C.3)."""
    checked = await ledger_state(conn, case_id)  # before the counts, as its contract says
    counts = await sign_off_counts(conn, case_id)
    out = ReadingLeftOut(read_by_origin=counts.read_by_origin, open_pages=list(counts.open_pages))
    if not checked:
        out.checking = True
    return out


async def _read_pages(request: Request, conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID) -> set[uuid.UUID]:
    """The pages whose current picture the person has read."""
    log: PageReadLog = request.app.state.page_reads
    return await log.own_read_page_ids(conn, case_id, person_id)


async def _is_named_expert(conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Only their read ends an obligation."""
    cur = await conn.execute("select 1 from app.cases where id = %s and named_expert_id = %s", (case_id, person_id))
    return await cur.fetchone() is not None


async def _pile_entries(
    request: Request, conn: DbConn, case_id: uuid.UUID, person_id: uuid.UUID, shown: list[PlacedEntry]
) -> list[PileEntry]:
    """The entries as they are sent: where each is, and everything else only for a page the person asking has read
    (rule 3)."""
    read = await _read_pages(request, conn, case_id, person_id)
    open_to = [e for e in shown if e.page_id in read]
    detail = await _detail(request, conn, case_id, open_to) if open_to else None
    mine = bool(open_to) and await _is_named_expert(conn, case_id, person_id)
    return [
        PileEntry(
            id=e.id,
            first_page=e.page_no,
            section_position=e.section_position,
            list="to_read" if e.to_read else "other",
            sort_order=e.sort_order,
            read=e.page_id in read,
            **(detail.of(e, again=mine and e.to_read) if detail and e.page_id in read else {}),
        )
        for e in shown
    ]


@dataclass
class _Detail:
    """What is looked up once for the entries of read pages, and how each one's part is put together."""

    rows: dict[uuid.UUID, dict[str, Any]]
    terms: dict[uuid.UUID, AcceptedTerm]
    strengths: dict[uuid.UUID, str]
    numbers: dict[uuid.UUID, int]
    pages: dict[uuid.UUID, int]
    pack: MergedPack | None
    obligations: Sequence[PageObligation]
    answers: dict[uuid.UUID, Assessment]

    def label(self, reason_key: str | None) -> str | None:
        return self.pack.focus_reason_label(reason_key) if self.pack and reason_key else None

    def of(self, e: PlacedEntry, *, again: bool) -> dict[str, Any]:
        """What an entry says once its page is read; `again` when that read did not count and the page is still owed."""
        row = self.rows.get(e.entry_id) if e.entry_id else None
        owed = {
            (o.origin, o.label_key): ObligationOut(
                origin=cast(ObligationOrigin, o.origin), label_key=o.label_key, label=self.label(o.label_key)
            )
            for o in self.obligations
            if o.page_id == e.page_id and o.entry_id in (None, e.entry_id)
        }
        answer = self.answers.get(e.entry_id) if e.entry_id else None
        graded = answer if answer and answer.grade else None
        return {
            "kind": row["kind"] if row else None,
            "event_date": row["event_date"] if row else None,
            "date_basis": row["date_basis"] if row else None,
            "matched": [
                MatchedOut(
                    term_id=m.term_id,
                    term=self._term(m.term_id),
                    page_no=self.pages[m.page_id],
                    word_ids=list(m.word_ids),
                )
                for m in e.matched
                if m.page_id in self.pages
            ],
            "raises": _reasons(e.raises, self),
            "obligations": list(owed.values()),
            "issues": self._issues(e.raises),
            "grades": [
                GradeOut(
                    issue_id=None,
                    grade=graded.grade,
                    reason_key=graded.reason_key,
                    label=self.label(graded.reason_key),
                    word_ids=list(graded.word_ids),
                    run_id=graded.run_id,
                )
            ]
            if graded and graded.grade
            else [],
            "processing_state": answer.status if answer else None,
            **({"read_again": True} if again else {}),
        }

    def _term(self, term_id: uuid.UUID | None) -> str | None:
        term = self.terms.get(term_id) if term_id else None
        return term.term if term else None

    def _issues(self, raised: Sequence[EntryRaise]) -> list[IssueLinkOut]:
        """The searches' findings grouped by the issue of the word each was found by; those with no word together."""
        links: dict[uuid.UUID | None, list[EvidenceOut]] = {}
        for r in raised:
            term = self.terms.get(r.term_id) if r.term_id else None
            links.setdefault(term.issue_id if term else None, []).append(
                EvidenceOut(
                    source=_SOURCES[r.route],
                    route=r.route,
                    strength=self.strengths.get(r.term_id) if r.term_id else None,
                    reason_key=r.reason_key,
                    label=self.label(r.reason_key),
                    mention=r.mention,
                    term_id=r.term_id,
                    term=self._term(r.term_id),
                    word_ids=list(r.word_ids),
                )
            )
        return [
            IssueLinkOut(issue_id=i, issue_number=self.numbers.get(i) if i else None, evidence=found)
            for i, found in links.items()
        ]


_SOURCES: dict[str, Literal["word", "rule", "ai"]] = {
    "words": "word",
    "codes": "word",
    "rules": "rule",
    "meaning": "ai",
    "ai_read": "ai",
}


async def _detail(request: Request, conn: DbConn, case_id: uuid.UUID, entries: list[PlacedEntry]) -> _Detail:
    entry_ids = [e.entry_id for e in entries if e.entry_id]
    return _Detail(
        rows=await _entry_rows(conn, case_id, entry_ids),
        terms={t.id: t for t in await accepted_terms(conn, case_id)},
        strengths=await term_strengths(conn, case_id),
        numbers={i.id: i.number for i in await focus_issues(conn, case_id)},
        pages=await _page_numbers(conn, case_id, {m.page_id for e in entries for m in e.matched}),
        pack=await _case_pack(request, conn, case_id),
        obligations=await page_obligations(conn, case_id, [e.page_id for e in entries]),
        answers=await entry_assessments(conn, case_id),
    )


@router.get("/focus/searches", response_model=FocusSearchesOut, response_model_exclude_unset=True)
async def list_searches(case_id: uuid.UUID, access: View, _on: On, conn: DbConn) -> FocusSearchesOut:
    """How each search the current version froze went; one with no run recorded yet is `not_finished`, never left out.
    A version confirmed before runs were recorded lists none, so nothing untrue is said of it."""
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
        )
        for route in ROUTES
        for run in [runs.get(route)]
        if run or (recorded and route in settings.routes)
    ]
    return FocusSearchesOut(focus_version=current.version, searches=searches)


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


def _reasons(raised: Sequence[EntryRaise], detail: _Detail) -> list[RaiseOut]:
    return [
        RaiseOut(
            route=r.route,
            reason_key=r.reason_key,
            label=detail.label(r.reason_key),
            mention=r.mention,
            term_id=r.term_id,
            term=detail._term(r.term_id),
            word_ids=list(r.word_ids),
        )
        for r in raised
    ]


async def _entry_rows(conn: DbConn, case_id: uuid.UUID, entry_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    cur = await conn.execute(
        "select id, kind, event_date, date_basis from app.record_entries"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and id = any(%s)",
        (case_id, entry_ids),
    )
    found = {row[0]: {"kind": row[1], "event_date": row[2], "date_basis": row[3]} for row in await cur.fetchall()}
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
    """Record the entry's page as read. `entry_id` is the page's own for one listed with no entry (`PlacedEntry.id`)."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.unreadable, p.image_path from app.pages p"
        " where p.id = coalesce((select e.page_id from app.record_entries e where e.id = %s), %s)"
        " and p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined",
        (entry_id, entry_id, case_id),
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
    request: Request,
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
    rows = await focus_spot_check.entries(conn, case_id, draw["entry_ids"])
    # Read is of the page's current picture: what an entry is and when shows only then (rule 3).
    opened = await _read_pages(request, conn, case_id, person_id)
    entries = [
        SpotEntry(
            id=r["id"],
            kind=r["kind"] if r["page_id"] in opened else None,
            event_date=r["event_date"] if r["page_id"] in opened else None,
            date_basis=r["date_basis"] if r["page_id"] in opened else None,
            first_page=r["page"],
            last_page=r["page"],
            answer=answers.get(str(r["id"])),  # type: ignore[arg-type]
            read=r["page_id"] in opened,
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
    request: Request,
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
    return await _spot_view(request, conn, case_id, scope.person_id, bands.version, draw, cursor, limit)


@router.post("/focus/spot-check", response_model=FocusSpotCheckOut, response_model_exclude_unset=True)
async def draw_spot_check(
    request: Request,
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
    return await _spot_view(request, conn, case_id, scope.person_id, bands.version, draw, cursor, limit)


@router.put(
    "/focus/spot-check/answers/{entry_id}",
    response_model=SpotAnswerOut,
    response_model_exclude_unset=True,
)
async def answer_spot_check(
    request: Request,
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
        drawn = await focus_spot_check.entries(conn, case_id, [entry_id])
        if not drawn or drawn[0]["page_id"] not in await _read_pages(
            request, conn, case_id, scope.person_id
        ):  # an entry is judged only by someone who has read its page
            raise ApiError("not_read", "Please read the page before answering.", 409)
        try:
            await focus_spot_check.record_answer(conn, draw["id"], entry_id, body.answer)
        except CheckViolation:  # another answer landed at the same moment: the first one is kept
            raise ApiError("conflict", "That answer has been given and is kept as it was.", 409) from None
        draw = await focus_spot_check.find(conn, case_id, bands.focus_version_id)  # type: ignore[arg-type]
    elif given != body.answer:
        raise ApiError("conflict", "That answer has been given and is kept as it was.", 409)
    view = await _spot_view(request, conn, case_id, scope.person_id, bands.version, draw, cursor, limit)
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
