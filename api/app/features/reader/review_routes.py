"""Slice B routes: page states, late facts, settling and the expert's own look (ADR 0050, ADR 0049 rule 4).

All behind `PIPELINE_PROGRESSIVE_READY`. Every action answers 423 until the person has read the page (rule 3), takes
the `result_hash` they were looking at (409 `changed` when the page's facts have moved on), writes an append-only
event and, where it settles something, clears it through `resolve_fact` in the same transaction. Nothing is chosen
for the expert. Added to the reader router.

Lock order (core/contracts/page_states.py): the case's revision lock, then page rows, then fact rows.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated, Any, NamedTuple

from fastapi import Depends, Request

from app.core import audit
from app.core.ai import provenance
from app.core.auth.access import CaseAccess, require_case_access
from app.core.config import pipeline_progressive_ready
from app.core.contracts import page_reviews as reviews
from app.core.contracts import page_states, served
from app.core.contracts.document_words import apply_corrections
from app.core.contracts.reading import blind_read
from app.core.errors import ApiError
from app.core.http import CurrentScope, DbConn, release_connection
from app.core.packs import PackLibrary
from app.core.storage import CaseFileStorage, StorageError
from app.features.reader import fields as fact_fields
from app.features.reader import repo, review_repo
from app.features.reader import router as reader
from app.features.reader.review_schemas import (
    ConflictOut,
    DispositionIn,
    Done,
    DuplicateOut,
    OpenItem,
    OwnEyesIn,
    OwnEyesOut,
    PageReviewOut,
    ReadingState,
    ReadingStatePage,
    RegionOut,
    ResolveIn,
    Seen,
)

router = reader.router

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Settle = Annotated[CaseAccess, Depends(require_case_access("fact.verify"))]
Look = Annotated[CaseAccess, Depends(require_case_access("page.read"))]

_DONE_STATES = ("extracted", "checked", "failed")


def _on() -> None:
    if not pipeline_progressive_ready():
        raise ApiError("not_found", "Not found.", 404)


def _changed() -> ApiError:
    return ApiError("changed", "This page changed while you were looking at it. Check it again.", 409)


async def _read_page(
    conn: DbConn, case_id: uuid.UUID, page_no: int, person_id: uuid.UUID
) -> tuple[uuid.UUID, str | None]:
    """The page, once this person has read it: 423 before anything else is said about it (rule 3)."""
    if not await repo.has_read(conn, case_id, page_no, person_id):
        raise blind_read()
    found = await review_repo.page(conn, case_id, page_no)
    if found is None:
        raise ApiError("not_found", "We couldn't find that page.", 404)
    return found


async def _lock(conn: DbConn, case_id: uuid.UUID, page_no: int, page_id: uuid.UUID, seen: str) -> int:
    """Holds the page and the case's revision, and checks the person saw the page as it is now. Returns the number."""
    revision = await page_states.current_revision(conn, case_id, for_write=True)
    await repo.hold_page(conn, case_id, page_no)
    if await reviews.page_result_hash(conn, case_id, page_id) != seen:
        raise _changed()
    return revision.number


async def _review(conn: DbConn, case_id: uuid.UUID, page_id: uuid.UUID) -> reviews.PageReview | None:
    found = await reviews.page_reviews(conn, case_id, page_id)
    return found[0] if found else None


def new_information(review: reviews.PageReview | None) -> bool:
    return review is not None and bool(review.late_facts or review.acknowledgement_current is False)


@router.get("/reading-state", response_model=ReadingState, response_model_exclude_none=True)
async def reading_state(case_id: uuid.UUID, access: View, conn: DbConn, scope: CurrentScope) -> ReadingState:
    if not pipeline_progressive_ready():
        return ReadingState(enabled=False)
    pages = await page_states.page_states(conn, case_id)
    with_facts, processing, mine = await review_repo.reading_numbers(conn, case_id, scope.person_id)
    processed = sum(1 for p in pages if p.state in _DONE_STATES)
    # Only the case says processing is over (ADR 0050 section 4); a case never processed this way has nothing to wait
    # for. The pages cut so far being finished says nothing about those still to come.
    complete = processing in (None, "ready")
    return ReadingState(
        enabled=True,
        total=len(pages),
        processed=processed,
        pages_with_facts=with_facts,
        complete=complete,
        unsorted_pages=await review_repo.unsorted_pages(conn, case_id, pages, complete),
        pages=[ReadingStatePage(page_no=p.page_no, state=p.state, checked_by_you=p.page_no in mine) for p in pages],
    )


@router.get("/pages/{page_no}/review", response_model=PageReviewOut)
async def page_review(
    case_id: uuid.UUID, page_no: int, access: View, request: Request, conn: DbConn, scope: CurrentScope
) -> Any:
    _on()
    page_id, _ = await _read_page(conn, case_id, page_no, scope.person_id)
    review = await _review(conn, case_id, page_id)
    items = []
    for fact_id, needs, first, others in await review_repo.open_facts(conn, case_id, page_id):
        duplicates = []
        settled: set[str] = set()
        if "conflict" in needs:
            answers = await review_repo.answered(conn, case_id, fact_id)
            settled = set(answers)
            if any(choice == "keep_other" for choice, _ in answers.values()):
                before = await repo.fact(conn, case_id, fact_id, reader._crypto(request))
                if before is not None:
                    settled -= await _stale(request, conn, case_id, before, first, answers)
        if "possible_duplicate" in needs:
            for other, number in await review_repo.open_pairs(conn, case_id, fact_id):
                seen = await repo.has_read(conn, case_id, number, scope.person_id)
                duplicates.append(
                    DuplicateOut(
                        fact_id=other if seen else None,
                        page_no=number if seen else None,
                        result_version=await review_repo.result_version(conn, other) if seen else None,
                    )
                )
        items.append(
            OpenItem(
                fact_id=fact_id,
                needs=[n for n in needs if n != "late"],
                conflicts=[
                    ConflictOut(field=k, first_word_ids=first.get(k, []), other_word_ids=v)
                    for k, v in others.items()
                    if k not in settled
                ]
                if "conflict" in needs
                else [],
                duplicates=duplicates,
            )
        )
    dispositions = {d.region_id: d.disposition for d in review.region_dispositions} if review else {}
    own_eyes = review.own_eyes if review else []
    looked_at = {o.region_id for o in own_eyes if o.person_id == scope.person_id}
    return PageReviewOut(
        result_hash=await reviews.page_result_hash(conn, case_id, page_id),
        new_information=new_information(review),
        late_facts=review.late_facts if review else [],
        items=items,
        regions=[
            RegionOut(
                id=r.id,
                word_ids=r.word_ids,
                reason=r.reason,
                disposition=dispositions.get(r.id),
                checked_by_you=r.id in looked_at,
            )
            for r in await page_states.page_regions(conn, page_id)
        ],
        own_eyes=[_own_eyes_out(o) for o in own_eyes],
    )


def _own_eyes_out(check: reviews.OwnEyesCheck) -> OwnEyesOut:
    return OwnEyesOut.model_validate(check.model_dump(include=set(OwnEyesOut.model_fields)))


@router.post("/pages/{page_no}/late-facts/acknowledge", response_model=Done)
async def acknowledge_late_facts(
    case_id: uuid.UUID, page_no: int, body: Seen, access: Settle, conn: DbConn, scope: CurrentScope
) -> Done:
    _on()
    page_id, _ = await _read_page(conn, case_id, page_no, scope.person_id)
    revision = await _lock(conn, case_id, page_no, page_id, body.result_hash)
    review = await _review(conn, case_id, page_id)
    if review is None or not new_information(review):
        raise ApiError("conflict", "There is nothing new to check on this page.", 409)
    results = await reviews.page_results(conn, case_id, page_id)
    wanted = set(review.late_facts) | set(review.acknowledged_facts)
    named = [(i, v) for i, v in results if i in wanted] or results
    await repo.hold_facts(conn, [i for i, _ in named])
    await review_repo.add_acknowledgement(conn, case_id, page_id, scope.person_id, revision, named, body.result_hash)
    for fact_id in review.late_facts:
        await page_states.resolve_fact(conn, fact_id, "late")
    await page_states.record_revision(conn, case_id)
    await audit.record(conn, action="page.new_facts_acknowledged", target=f"page:{page_id}", case_id=case_id)
    return Done()


@router.post("/facts/{fact_id}/resolve", response_model=Done)
async def resolve(
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    body: ResolveIn,
    access: Settle,
    request: Request,
    conn: DbConn,
    scope: CurrentScope,
) -> Done:
    _on()
    crypto = reader._crypto(request)
    before = await repo.fact(conn, case_id, fact_id, crypto)
    if before is None:
        raise reader._fact_not_found()
    page_no = int(before["page_no"])
    page_id, _ = await _read_page(conn, case_id, page_no, scope.person_id)
    pairs: dict[uuid.UUID, int] = {}
    if body.item == "possible_duplicate":
        pairs = dict(await review_repo.open_pairs(conn, case_id, fact_id))
        if body.other_fact_id is not None or pairs:
            if body.other_fact_id not in pairs:
                raise _changed()
            if not await repo.has_read(conn, case_id, pairs[body.other_fact_id], scope.person_id):
                raise blind_read()
    other = body.other_fact_id if body.other_fact_id in pairs else None
    revision = await _lock(conn, case_id, page_no, page_id, body.result_hash)
    await repo.hold_page_of(conn, case_id, fact_id)
    if other is not None:
        await repo.hold_page_of(conn, case_id, other)
    ids = [fact_id] if other is None else [fact_id, other]
    await repo.hold_facts(conn, ids)
    before = await repo.fact(conn, case_id, fact_id, crypto)
    open_item = {r[0]: r for r in await review_repo.open_facts(conn, case_id, page_id)}.get(fact_id)
    if before is None or open_item is None or body.item not in open_item[1]:
        raise _changed()
    _, needs, first, others = open_item

    if body.item == "conflict":
        await _answer_conflict(request, conn, case_id, body, before, needs, first, others, scope.person_id, revision)
    else:
        if other is not None and await review_repo.result_version(conn, other) != body.other_result_version:
            raise _changed()
        for one in ids:
            await review_repo.add_resolution(
                conn, case_id, scope.person_id, revision, one, body.item, None, body.choice, []
            )
        if other is not None:  # only a possible duplicate names one
            await review_repo.close_pair(conn, case_id, fact_id, other)
        for one in ids:
            if body.item != "possible_duplicate" or not await review_repo.open_pairs(conn, case_id, one):
                await page_states.resolve_fact(conn, one, body.item)
    await page_states.record_revision(conn, case_id)
    await audit.record(conn, action="fact.item_settled", target=f"fact:{fact_id}", case_id=case_id)
    return Done()


async def _answer_conflict(
    request: Request,
    conn: DbConn,
    case_id: uuid.UUID,
    body: ResolveIn,
    before: dict[str, Any],
    needs: list[str],
    first: dict[str, list[str]],
    others: dict[str, list[list[str]]],
    person_id: uuid.UUID,
    revision: int,
) -> None:
    """One field's answer is its event and nothing else. With the last one, the note is cleared and every other
    reading kept goes into the fact in one change, so the database never sees a checked fact change while a note is
    open. Anything that would stop that change is refused before the answer is recorded."""
    field, fact_id = str(body.field), before["id"]
    answers = await review_repo.answered(conn, case_id, fact_id)
    stale = await _stale(request, conn, case_id, before, first, answers)
    if field not in others or (field in answers and field not in stale):
        raise _changed()
    if stale and field not in stale and set(others) <= {*answers, field}:
        raise _changed()  # an earlier answer no longer holds: nothing is recorded, and it is offered again
    answers = {f: answer for f, answer in answers.items() if f not in stale}
    chosen = first.get(field, [])
    kept = {f: words for f, (choice, words) in answers.items() if choice == "keep_other"}
    if body.choice == "keep_other":
        if body.word_ids not in others[field]:
            raise ApiError("invalid", "Choose one of the readings shown.", 422)
        chosen = kept[field] = body.word_ids
    last = set(others) <= {*answers, field}
    if last and before["status"] in reader._CHECKED and set(needs) - {"conflict"}:
        raise ApiError("other_note_first", "Deal with the other note on this fact first, then choose again.", 409)
    swapped = None
    if kept and (last or body.choice == "keep_other"):
        swapped = await _swapped(request, conn, case_id, before, first, kept)
    await review_repo.add_resolution(
        conn, case_id, person_id, revision, fact_id, "conflict", field, body.choice, chosen
    )
    if not last:
        return
    await page_states.resolve_fact(conn, fact_id, "conflict")
    if swapped is not None:
        await _take(request, conn, case_id, fact_id, swapped, person_id)


async def _stale(
    request: Request,
    conn: DbConn,
    case_id: uuid.UUID,
    before: dict[str, Any],
    first: dict[str, list[str]],
    answers: dict[str, tuple[str, list[str]]],
) -> set[str]:
    """The fields whose kept other reading can no longer be swapped in (a word corrected since it was chosen): the
    expert is asked about them again."""
    kept = {f: words for f, (choice, words) in answers.items() if choice == "keep_other"}
    if not kept:
        return set()
    try:
        await _swapped(request, conn, case_id, before, first, kept)
    except ApiError as refused:
        if refused.code == "cannot_swap":
            return set(kept)
    return set()


class _Swapped(NamedTuple):
    value: str
    fields: dict[str, Any]
    word_ids: list[str]


async def _swapped(
    request: Request,
    conn: DbConn,
    case_id: uuid.UUID,
    before: dict[str, Any],
    first: dict[str, list[str]],
    kept: dict[str, list[str]],
) -> _Swapped:
    """The fact with the other readings in place of the first ones: its text and its fields both built here from the
    page's words (rule 2), as the pipeline builds them. 409 for a fact in a served report (rule 8); 422
    `cannot_swap` where the two cannot be made to agree."""
    if await served.cited_in_served(conn, case_id, before["id"]):
        raise reader._served()
    words, corrections = await repo.page_reading(conn, reader._crypto(request), case_id, before["page_id"])

    def said(ids: list[str]) -> str:
        read_now = apply_corrections(words, corrections, cited=ids)
        return " ".join(read_now[w] for w in words if w in ids and read_now.get(w))

    # A value that is not the text of its words (typed by the expert) cannot be rebuilt from them.
    if before["value"] and provenance.atoms(before["value"]) != provenance.atoms(said(before["word_ids"])):
        raise _cannot_swap()
    for name in kept:
        # Judged against every other part, answered or not, so that the order of answering makes no difference.
        if set(first.get(name, [])) <= {w for other, ids in first.items() if other != name for w in ids}:
            raise _cannot_swap()
    staying = {w for name, ids in first.items() if name not in kept for w in ids}
    dropped = {w for name in kept for w in first.get(name, [])} - staying
    cited = (set(before["word_ids"]) - dropped) | {w for ids in kept.values() for w in ids}
    word_ids = [w for w in words if w in cited]
    for ids in (word_ids, *kept.values()):  # rule 2, as for any value checked as it stands
        if not repo.shows_unchanged(said(ids), ids, apply_corrections(words, corrections, cited=ids)):
            raise _cannot_swap()

    codes = await repo.case_codes(conn, case_id)
    if codes is None:
        raise reader._fact_not_found()
    library: PackLibrary = request.app.state.packs
    types = fact_fields.kinds(library.for_case(codes).fact_kinds()).get(before["kind"])
    fields = dict(before["fields"])
    for name, ids in kept.items():
        if name not in fields:
            if name != "value":
                raise _cannot_swap()
            continue
        was, text = fields[name], said(ids)
        if isinstance(was, bool) or (types or {}).get(name) == "date":
            raise _cannot_swap()
        try:
            fields[name] = type(was)(text) if isinstance(was, int | float) else text
        except ValueError:
            raise _cannot_swap() from None
    if not fact_fields.fits(types, fields):
        raise _cannot_swap()
    return _Swapped(said(word_ids), fields, word_ids)


async def _take(
    request: Request, conn: DbConn, case_id: uuid.UUID, fact_id: uuid.UUID, new: _Swapped, person_id: uuid.UUID
) -> None:
    """A checked fact becomes `edited`, with its log row, as for a change typed by hand."""
    crypto = reader._crypto(request)
    before = await repo.fact(conn, case_id, fact_id, crypto)  # as it is with the note cleared
    if before is None:
        raise _changed()
    checked = before["status"] in reader._CHECKED
    after = await repo.change_fact(
        conn,
        fact_id,
        before["version"],
        case_id=case_id,
        crypto=crypto,
        status="edited" if checked else before["status"],
        new_value=new.value,
        word_ids=new.word_ids,
        page_id=before["page_id"],
        bbox=await repo.word_box(conn, before["page_id"], new.word_ids),
        fields=new.fields,
        event_date=before["event_date"],
    )
    if after is None:
        raise _changed()
    if checked:
        await repo.log_check(conn, case_id, person_id, "edit", before, after)


def _cannot_swap() -> ApiError:
    return ApiError("cannot_swap", "This part can't be swapped here. Mark the fact as not right instead.", 422)


@router.post("/pages/{page_no}/regions/{region_id}/disposition", response_model=Done)
async def settle_region(
    case_id: uuid.UUID,
    page_no: int,
    region_id: uuid.UUID,
    body: DispositionIn,
    access: Settle,
    conn: DbConn,
    scope: CurrentScope,
) -> Done:
    _on()
    page_id, _ = await _read_page(conn, case_id, page_no, scope.person_id)
    revision = await _lock(conn, case_id, page_no, page_id, body.result_hash)
    live = await review_repo.region(conn, page_id, region_id)
    if live is None:
        raise ApiError("not_found", "We couldn't find that part of the page.", 404)
    if not live:
        raise _changed()
    if await review_repo.last_disposition(conn, case_id, region_id) != body.disposition:
        await review_repo.add_disposition(
            conn, case_id, page_id, scope.person_id, revision, region_id, body.disposition
        )
        await page_states.record_revision(conn, case_id)
        await audit.record(conn, action="page.region_settled", target=f"page:{page_id}", case_id=case_id)
    return Done()


@router.post("/pages/{page_no}/own-eyes", response_model=OwnEyesOut)
async def record_own_eyes(
    case_id: uuid.UUID,
    page_no: int,
    body: OwnEyesIn,
    access: Look,
    request: Request,
    conn: DbConn,
    scope: CurrentScope,
) -> OwnEyesOut:
    _on()
    crypto = reader._crypto(request)
    storage: CaseFileStorage | None = getattr(request.app.state, "storage", None)
    page_id, path = await _read_page(conn, case_id, page_no, scope.person_id)
    if storage is None:
        raise ApiError("unavailable", "File storage is not ready.", 503)
    if path is None:
        raise ApiError("conflict", "This page has no picture to check yet.", 409)
    key = await crypto.key(conn, case_id)
    await release_connection(request)  # no connection while Storage answers
    try:
        picture = await crypto.open_with(key, case_id, await storage.get(path), purpose=path)
    except StorageError:
        raise ApiError("unavailable", "The page picture could not be fetched. Try again.", 503) from None
    digest = hashlib.sha256(picture).hexdigest()
    named = "fact.verify" in access.allowed_actions
    check_id = uuid.uuid4()
    async with request.app.state.database.request(scope) as fresh:
        revision = await _lock(fresh, case_id, page_no, page_id, body.result_hash)
        await review_repo.hold_page_to_look(fresh, page_id)  # row-level security skips `_lock`'s for a helper
        regions = body.region_ids + ([body.region_id] if body.region_id else [])
        if not await review_repo.in_page(fresh, page_id, case_id, body.fact_ids, list(set(regions))):
            raise ApiError("invalid", "That is not on this page.", 422)
        for one in set(regions):
            if not await review_repo.region(fresh, page_id, one):
                raise _changed()  # the part has been replaced, as for settling it
        now = await review_repo.page(fresh, case_id, page_no)
        if now is None or now[1] != path:
            raise _changed()  # the picture that was hashed is no longer the page's
        limitation = (body.limitation or "").strip()
        sealed = (
            await crypto.encrypt(fresh, case_id, limitation.encode(), purpose=reviews.limitation_purpose(check_id))
            if limitation
            else None
        )
        await review_repo.add_own_eyes(
            fresh,
            check_id,
            case_id,
            page_id,
            scope.person_id,
            revision,
            digest,
            body.region_id,
            body.outcome,
            body.fact_ids,
            body.region_ids,
            sealed,
        )
        if named:
            await page_states.record_revision(fresh, case_id)
        await audit.record(fresh, action="page.checked_by_eye", target=f"page:{page_id}", case_id=case_id)
        review = await _review(fresh, case_id, page_id)
    assert review is not None  # noqa: S101 (the row just written)
    return _own_eyes_out(next(o for o in review.own_eyes if o.id == check_id))


async def before_check(conn: DbConn, case_id: uuid.UUID, fact_id: uuid.UUID, page_id: uuid.UUID) -> None:
    """A fact that was acknowledged cannot be checked once the page changed again, until it is acknowledged again."""
    if not pipeline_progressive_ready():
        return
    review = await _review(conn, case_id, page_id)
    if review and review.acknowledgement_current is False and fact_id in review.acknowledged_facts:
        raise ApiError(
            "new_information",
            "New information found since you read this page. Please check it before using it",
            409,
        )


async def hold_revision(conn: DbConn, case_id: uuid.UUID) -> None:
    """For a check of a fact: the revision lock, taken before any page or fact row."""
    if pipeline_progressive_ready():
        await page_states.current_revision(conn, case_id, for_write=True)


async def record_checked_revision(conn: DbConn, case_id: uuid.UUID) -> None:
    """A checked fact is a change to the case: record it."""
    if pipeline_progressive_ready():
        await page_states.record_revision(conn, case_id)
