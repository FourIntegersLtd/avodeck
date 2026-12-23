"""Screen 06: what you've been asked (architecture 5.2, slice C brief, scenario S7).

The questions and assumptions found in the letter (`extract_questions`), each with its exact words.
Only the named expert confirms, edits or locks them (`question.confirm`). An edit keeps the exact
words and adds the expert's own (`confirmed_text`). "Confirm all" locks the set; D, E and F wait for
that lock through `require_questions_locked` (409 `questions_not_confirmed` until then). A newer letter
with a new question reopens a confirmed set and says so; so does a letter recorded without its file.
Oral instructions carry no questions: they never reopen or hide the set. When reading a letter fails the
screen says so and `read-again` queues it again (an expert or an assistant, `case.upload`). Notes to the
instructing parties are drafted for every current one (S4).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, Query, Request, Response
from psycopg.errors import RaiseException
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import audit
from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.focus import on_for_case
from app.core.errors import ApiError
from app.core.http import DbConn, IfMatch, etag, stale
from app.core.jobs import registry
from app.core.pdf import render_page, split_pages
from app.features.setup import focus
from app.features.setup.common import CODE, invalid, not_found
from app.features.setup.identity import name_recorded
from app.features.setup.jobs import read_document, scan_verdict
from app.features.setup.letter import same_question, short_title
from app.features.setup.notes import NoteDraft, NoteItem, NoteTopic, draft
from app.features.setup.router import router
from app.features.setup.routes_case import Crypto, ViewContent, _pack, conflict

Confirm = Annotated[CaseAccess, Depends(require_case_access("question.confirm"))]
Draft = Annotated[CaseAccess, Depends(require_case_access("request.draft"))]
Upload = Annotated[CaseAccess, Depends(require_case_access("case.upload"))]


class QuestionOut(BaseModel):
    id: uuid.UUID
    instruction_version_id: uuid.UUID | None
    source_instruction_version_id: uuid.UUID | None = Field(
        default=None, description="The instruction version this question was extracted from (immutable)."
    )
    source: str = Field(default="letter", description="Who found this question: 'letter' or 'expert'.")
    number: int
    text_verbatim: str
    confirmed_text: str | None
    short_title: str = Field(
        description="A label of at most 40 characters for tabs and lists (the model's, else its first clause)."
    )
    source_word_ids: list[str]
    para_ref: str | None
    page: int | None = Field(default=None, description="The first page in source_word_ids (e.g. p2w14 → 2).")
    kind: str
    outside_expertise: bool
    outside_expertise_source: Literal["pack", "expert"] | None = Field(
        default=None, description="Who says the question is outside the expert's expertise."
    )
    answer_parts: list[str] | None = Field(
        default=None, description="Question-part keys still answered when the question is outside expertise."
    )
    status: str
    version: int
    same_as: uuid.UUID | None = Field(
        default=None, description="On a letter question not yet confirmed: the expert's added question it repeats."
    )
    removable: bool = Field(default=False, description="The expert added it and can still delete it.")


class AssumptionOut(BaseModel):
    id: uuid.UUID
    instruction_version_id: uuid.UUID | None
    number: int
    text_verbatim: str
    confirmed_text: str | None
    source_word_ids: list[str]
    para_ref: str | None
    status: str
    version: int


class LetterItem(BaseModel):
    """A cited paragraph of the letter, ready to show: the words the question or assumption came from."""

    id: uuid.UUID
    kind: Literal["question", "assumption"]
    para_ref: str
    text_verbatim: str
    outside_expertise: bool = False


class Questions(BaseModel):
    instruction_version_id: uuid.UUID | None
    version_no: int | None
    locked: bool
    reading: bool = Field(description="A letter is still being read.")
    unread: bool = Field(default=False, description="A letter is not read yet, so the set cannot be confirmed.")
    read_failed: bool = Field(default=False, description="Reading a letter failed; it can be read again.")
    reopened: bool = Field(description="A new letter added a question to a confirmed set; confirm again.")
    rejected: int = Field(description="Suggestions refused because their words were not in the letter.")
    warnings: list[str] = Field(description="i18n keys.")
    questions: list[QuestionOut]
    assumptions: list[AssumptionOut]
    confirmed_count: int = Field(description="Questions and assumptions confirmed, of `total`.")
    total: int = Field(description="All questions and assumptions in the set, whatever `answerable` says.")
    letter: list[LetterItem] = Field(
        description="Items that cite a paragraph, in paragraph order (numbers count as numbers)."
    )


_PARA_PART = re.compile(r"(\d+)")


def _para_key(ref: str) -> list[tuple[int, int, str]]:
    """Paragraph references in reading order: digit runs compare as numbers, the rest as lower-case text."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in _PARA_PART.split(ref) if p]


_Q = (
    "select id, instruction_version_id, source_instruction_version_id, source,"
    " number, text_verbatim, confirmed_text, short_title, source_word_ids, para_ref,"
    " kind,"
    " outside_expertise, outside_expertise_source, answer_parts, status, version, created_at from app.questions"
)
_A = (
    "select id, instruction_version_id, source_instruction_version_id,"
    " number, text_verbatim, confirmed_text, source_word_ids, para_ref, status,"
    " version from app.assumptions"
)


_PAGE_RE = re.compile(r"^p(\d+)w")


def _page(word_ids: list[str]) -> int | None:
    """The first page number from source_word_ids (e.g. 'p2w14' → 2)."""
    if word_ids:
        m = _PAGE_RE.match(word_ids[0])
        if m:
            return int(m.group(1))
    return None


def _question(row: dict[str, Any]) -> QuestionOut:
    """A stored question; one read before short titles existed gets its first clause."""
    return QuestionOut(
        **{
            **row,
            "short_title": short_title(row["text_verbatim"], row["short_title"]),
            "page": _page(row.get("source_word_ids") or []),
        }
    )


async def _latest(conn: DbConn, case_id: uuid.UUID) -> dict[str, Any] | None:
    """The latest version that can carry questions (oral instructions carry none), with how its reading went.

    `unread`: some letter with its file has not been read yet; `failed`: the case's latest reading job failed.
    """
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select v.id, v.version_no, v.locked_at is not null as locked, v.document_id,"
            " e.instruction_version_id is not null as read, coalesce(e.reopened, false) as reopened,"
            " coalesce(e.rejected, 0) as rejected,"
            " exists (select 1 from app.instruction_versions u where u.case_id = v.case_id and u.kind <> 'oral'"
            "   and u.document_id is not null and not exists (select 1 from app.instruction_extractions x"
            "   where x.instruction_version_id = u.id)) as unread,"
            " exists (select 1 from app.instruction_versions u"
            "   join app.document_scans s on s.document_id = u.document_id"
            "   where u.case_id = v.case_id and u.kind <> 'oral' and not s.clean and not exists (select 1"
            "   from app.instruction_extractions x where x.instruction_version_id = u.id)) as blocked,"
            " coalesce((select j.status = 'failed' from app.jobs j where j.case_id = v.case_id"
            "   and j.kind = 'extract_questions' order by j.created_at desc, j.updated_at desc limit 1), false)"
            "   as failed"
            " from app.instruction_versions v"
            " left join app.instruction_extractions e on e.instruction_version_id = v.id"
            " where v.case_id = %s and v.kind <> 'oral' order by v.version_no desc limit 1",
            (case_id,),
        )
        return await cur.fetchone()


async def _issues_failed(conn: DbConn, case_id: uuid.UUID, latest: dict[str, Any] | None) -> bool:
    """The letters are read, but the case's latest reading job failed with focused review on: a letter may wait for
    its issues. (The worker alone sees which step finished; a job that finds none to ask for simply ends.)"""
    return bool(
        latest and latest["read"] and not latest["unread"] and latest["failed"] and await on_for_case(conn, case_id)
    )


async def _letter_was_read(conn: DbConn, case_id: uuid.UUID) -> bool:
    """The reading that fills in the case details has finished for this case."""
    cur = await conn.execute("select exists (select 1 from app.prefill_runs where case_id = %s)", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


@router.get("/cases/{case_id}/questions", response_model=Questions)
async def list_questions(
    case_id: uuid.UUID,
    access: ViewContent,
    conn: DbConn,
    answerable: Annotated[
        bool, Query(description="Only the questions the expert has confirmed or edited, in number order.")
    ] = False,
) -> Questions:
    latest = await _latest(conn, case_id)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{_Q} where case_id = %s order by number, id", (case_id,))  # noqa: S608
        rows = await cur.fetchall()
        questions = [_question(r) for r in rows]
        await cur.execute("select max(locked_at) as at from app.instruction_versions where case_id = %s", (case_id,))
        last_lock = (await cur.fetchone() or {}).get("at")
        _mark_own(questions, rows, last_lock, bool(latest and latest["locked"]))
        await cur.execute(f"{_A} where case_id = %s order by number, id", (case_id,))  # noqa: S608
        assumptions = [AssumptionOut(**r) for r in await cur.fetchall()]
    cited = [(q.para_ref, q.id, "question", q.text_verbatim, q.outside_expertise) for q in questions if q.para_ref] + [
        (a.para_ref, a.id, "assumption", a.text_verbatim, False) for a in assumptions if a.para_ref
    ]
    letter = [
        LetterItem(id=i, kind=k, para_ref=ref, text_verbatim=text, outside_expertise=out)  # type: ignore[arg-type]
        for ref, i, k, text, out in sorted(cited, key=lambda c: _para_key(str(c[0])))
    ]
    done = sum(q.status in ("confirmed", "edited") for q in questions)
    confirmed_count = done + sum(a.status in ("confirmed", "edited") for a in assumptions)
    total = len(questions) + len(assumptions)
    locked = bool(latest and latest["locked"])
    unread = bool(latest and latest["unread"])
    blocked = unread and bool(latest and latest["blocked"])
    read_failed = (unread and not blocked and bool(latest and latest["failed"])) or await _issues_failed(
        conn, case_id, latest
    )
    needs_name = unread and not blocked and not await name_recorded(conn, case_id)
    reading = unread and not read_failed and not blocked and not needs_name
    reopened = bool(latest and latest["reopened"] and not locked)
    warnings = []
    if blocked:
        warnings.append("setup.questions.warning.letter_blocked")
    if read_failed:
        # one message about the letter: if the other reading of it found things, it was not unreadable
        warnings.append(
            "setup.questions.warning.questions_failed"
            if await _letter_was_read(conn, case_id)
            else "setup.questions.warning.read_failed"
        )
    if needs_name:
        warnings.append("setup.questions.warning.needs_name")
    if reopened:
        warnings.append("setup.questions.warning.reopened")
    if latest and latest["document_id"] is None and not locked:
        warnings.append("setup.questions.warning.letter_without_file")
    if latest and latest["rejected"]:
        warnings.append("setup.questions.warning.rejected")
    flagged_by = {q.outside_expertise_source for q in questions if q.outside_expertise}
    if "expert" in flagged_by:
        warnings.append("setup.questions.warning.outside_expertise")
    elif flagged_by:
        warnings.append("setup.questions.warning.outside_expertise_pack")
    return Questions(
        instruction_version_id=latest["id"] if latest else None,
        version_no=latest["version_no"] if latest else None,
        locked=locked,
        reading=reading,
        unread=unread,
        read_failed=read_failed,
        reopened=reopened,
        rejected=int(latest["rejected"]) if latest else 0,
        warnings=warnings,
        questions=[q for q in questions if q.status in ("confirmed", "edited")] if answerable else questions,
        assumptions=assumptions,
        confirmed_count=confirmed_count,
        total=total,
        letter=letter,
    )


def _mark_own(
    questions: list[QuestionOut], rows: list[dict[str, Any]], last_lock: datetime | None, locked: bool
) -> None:
    """Which questions the expert may delete (those added since any confirmed set, as `app.question_remove`
    allows), and which letter questions not yet confirmed repeat one of them."""
    for q, row in zip(questions, rows, strict=True):
        q.removable = not locked and q.source == "expert" and (last_lock is None or row["created_at"] > last_lock)
    mine = [q for q in questions if q.removable]
    for q in questions:
        if q.source != "expert" and q.status == "suggested":
            q.same_as = next(
                (m.id for m in mine if same_question(m.text_verbatim, m.para_ref, q.text_verbatim, q.para_ref)), None
            )


class QuestionUpdate(BaseModel):
    """`text` is the expert's own wording (the exact words stay); `confirm` accepts the exact words."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, min_length=1, max_length=3000)
    confirm: bool | None = None
    kind: str | None = Field(default=None, pattern=CODE)
    outside_expertise: bool | None = None
    para_ref: str | None = Field(
        default=None,
        max_length=20,
        pattern=r"^$|^\d{1,3}(\([a-z]{1,4}\)|\(\d{1,2}\))?$",
        description="Only for a question the expert added; an empty string takes it off.",
    )

    @model_validator(mode="after")
    def _something(self) -> QuestionUpdate:
        if self.model_dump(exclude_none=True) == {}:
            raise ValueError("nothing to change")
        if self.text is not None and self.confirm:
            raise ValueError("send your wording or confirm the exact words, not both")
        return self


class AssumptionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, min_length=1, max_length=3000)
    confirm: bool | None = None

    @model_validator(mode="after")
    def _something(self) -> AssumptionUpdate:
        if self.text is None and not self.confirm:
            raise ValueError("nothing to change")
        if self.text is not None and self.confirm:
            raise ValueError("send your wording or confirm the exact words, not both")
        return self


async def _refuse_if_locked(conn: DbConn, case_id: uuid.UUID) -> None:
    latest = await _latest(conn, case_id)
    if latest and latest["locked"]:
        raise conflict("The questions are confirmed. A new letter reopens them.")


def _changes(status: str, text: str | None, confirm: bool | None) -> dict[str, Any]:
    if text is not None:
        if status == "confirmed":
            raise conflict("This question is already confirmed in its own words.")
        return {"confirmed_text": text, "status": "edited"}
    if confirm and status == "suggested":
        return {"status": "confirmed"}
    return {}


async def _update(conn: DbConn, table: str, row_id: uuid.UUID, version: int, changes: dict[str, Any]) -> None:
    if not changes:
        return
    sets = ", ".join(f"{k} = %s" for k in changes)
    try:
        cur = await conn.execute(
            f"update app.{table} set {sets} where id = %s and version = %s returning id",  # noqa: S608
            (*changes.values(), row_id, version),
        )
    except RaiseException:
        raise conflict("This change is not allowed.") from None
    if await cur.fetchone() is None:
        raise stale()


async def _row(conn: DbConn, sql: str, row_id: uuid.UUID, case_id: uuid.UUID) -> dict[str, Any]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{sql} where id = %s and case_id = %s", (row_id, case_id))  # noqa: S608
        row = await cur.fetchone()
    if row is None:
        raise not_found()
    return row


@router.patch("/cases/{case_id}/questions/{question_id}", response_model=QuestionOut)
async def update_question(
    case_id: uuid.UUID,
    question_id: uuid.UUID,
    body: QuestionUpdate,
    access: Confirm,
    if_match: IfMatch,
    request: Request,
    response: Response,
    conn: DbConn,
) -> QuestionOut:
    row = await _row(conn, _Q, question_id, case_id)
    if row["version"] != if_match:
        raise stale()
    await _refuse_if_locked(conn, case_id)
    own = row["source"] == "expert"
    if body.para_ref is not None and not own:
        raise invalid("para_ref")
    if own and body.text is not None:  # their own words: corrected in place, there is no letter wording to keep
        changes: dict[str, Any] = {
            "text_verbatim": body.text,
            "confirmed_text": None,
            "short_title": short_title(body.text),
        }
    else:
        changes = _changes(row["status"], body.text, body.confirm)
    if body.para_ref is not None:
        changes["para_ref"] = body.para_ref or None
    if body.kind is not None:
        pack = await _pack(request, conn, case_id)
        if body.kind not in {q["key"] for q in pack.question_types()}:
            raise invalid("kind")
        changes["kind"] = body.kind
        # the pack's view of the new kind is a suggestion; what the expert said themselves stays
        if row["status"] == "suggested" and row["outside_expertise_source"] != "expert":
            suggested = body.kind in set(pack.outside_expertise_question_types())
            changes["outside_expertise"] = suggested
            changes["answer_parts"] = (pack.outside_expertise_parts() or None) if suggested else None
            changes["outside_expertise_source"] = "pack" if suggested else None
    if body.outside_expertise is not None:
        changes["outside_expertise"] = body.outside_expertise
        if row["status"] == "suggested":  # a confirmed question keeps its parts and source (database guard)
            parts = (await _pack(request, conn, case_id)).outside_expertise_parts()
            on = body.outside_expertise
            changes["answer_parts"] = (parts or None) if on else None
            changes["outside_expertise_source"] = "expert"  # their yes or their no
    await _update(conn, "questions", question_id, if_match, changes)
    if changes.get("status") in ("confirmed", "edited"):  # a confirmed question is also offered as an issue
        await focus.seed_issues_from_questions(conn, case_id, await _pack(request, conn, case_id))
    await audit.record(conn, action="question.changed", target=f"question:{question_id}", case_id=case_id)
    out = _question(await _row(conn, _Q, question_id, case_id))
    response.headers["etag"] = etag(out.version)
    return out


@router.patch("/cases/{case_id}/assumptions/{assumption_id}", response_model=AssumptionOut)
async def update_assumption(
    case_id: uuid.UUID,
    assumption_id: uuid.UUID,
    body: AssumptionUpdate,
    access: Confirm,
    if_match: IfMatch,
    response: Response,
    conn: DbConn,
) -> AssumptionOut:
    row = await _row(conn, _A, assumption_id, case_id)
    if row["version"] != if_match:
        raise stale()
    await _refuse_if_locked(conn, case_id)
    await _update(conn, "assumptions", assumption_id, if_match, _changes(row["status"], body.text, body.confirm))
    await audit.record(conn, action="assumption.changed", target=f"assumption:{assumption_id}", case_id=case_id)
    out = AssumptionOut(**await _row(conn, _A, assumption_id, case_id))
    response.headers["etag"] = etag(out.version)
    return out


class AddQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=3000)
    para_ref: str | None = Field(default=None, max_length=20, pattern=r"^\d{1,3}(\([a-z]{1,4}\)|\(\d{1,2}\))?$")
    kind: str = Field(pattern=CODE)


@router.post("/cases/{case_id}/questions", status_code=201, response_model=QuestionOut)
async def add_question(
    case_id: uuid.UUID,
    body: AddQuestion,
    access: Confirm,
    request: Request,
    response: Response,
    conn: DbConn,
) -> QuestionOut:
    """A question the model missed, added by the expert; it still needs confirming."""
    latest = await _latest(conn, case_id)
    if latest is None:
        raise not_found()
    await _refuse_if_locked(conn, case_id)
    pack = await _pack(request, conn, case_id)
    if body.kind not in {q["key"] for q in pack.question_types()}:
        raise invalid("kind")
    outside = body.kind in set(pack.outside_expertise_question_types())
    parts = pack.outside_expertise_parts() or None
    version_id = latest["id"]
    cur = await conn.execute(
        "insert into app.questions (case_id, instruction_version_id, source_instruction_version_id,"
        " number, text_verbatim, source_word_ids, source, para_ref, kind, outside_expertise,"
        " answer_parts, outside_expertise_source, short_title)"
        " values (%s, %s, %s, (select coalesce(max(number), 0) + 1 from app.questions where case_id = %s),"
        " %s, '{}'::text[], 'expert', %s, %s, %s, %s, %s, %s) returning id",
        (
            case_id,
            version_id,
            version_id,
            case_id,
            body.text,
            body.para_ref,
            body.kind,
            outside,
            parts if outside else None,
            "pack" if outside else None,
            short_title(body.text),
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    new_id = row[0]
    await audit.record(conn, action="question.added", target=f"question:{new_id}", case_id=case_id)
    out = _question(await _row(conn, _Q, new_id, case_id))
    response.headers["etag"] = etag(out.version)
    return out


@router.delete("/cases/{case_id}/questions/{question_id}", status_code=204)
async def delete_question(
    case_id: uuid.UUID, question_id: uuid.UUID, access: Confirm, if_match: IfMatch, conn: DbConn
) -> Response:
    """Take out a question the expert added (kept, hidden: migration 0382)."""
    row = await _row(conn, _Q, question_id, case_id)
    if row["version"] != if_match:
        raise stale()
    await _refuse_if_locked(conn, case_id)
    seeded = await focus.seeded_issue(conn, question_id)
    try:
        cur = await conn.execute("select app.question_remove(%s)", (question_id,))
    except psycopg.Error as refused:  # `app.refuse` raises its own SQLSTATE, not a plain RAISE
        if refused.diag.message_primary != "question_has_writing":
            raise
        raise ApiError(
            "question_has_writing", "You've already written on this question, so it can't be deleted.", 409
        ) from None
    removed = await cur.fetchone()
    if not (removed and removed[0]):
        raise conflict("Only a question you added, before you confirmed the questions, can be deleted.")
    if seeded:
        await focus.withdraw_issue_of_removed_question(conn, case_id, *seeded)
    await audit.record(conn, action="question.removed", target=f"question:{question_id}", case_id=case_id)
    return Response(status_code=204)


class Confirmed(BaseModel):
    instruction_version_id: uuid.UUID
    locked: bool
    questions: int
    assumptions: int


@router.post("/cases/{case_id}/questions/confirm-all", response_model=Confirmed)
async def confirm_all(case_id: uuid.UUID, access: Confirm, request: Request, conn: DbConn) -> Confirmed:
    latest = await _latest(conn, case_id)
    if latest is None:
        raise conflict("There are no instructions yet.")
    if latest["locked"]:
        raise conflict("The questions are already confirmed.")
    if latest["unread"]:
        if latest["blocked"]:
            raise ApiError("letter_blocked", "The letter was blocked for safety, so it cannot be read.", 409)
        if latest["failed"]:
            raise ApiError("letter_not_read", "The letter could not be read. Ask for it to be read again.", 409)
        raise conflict("The letter is still being read.")
    # Count questions and assumptions, and refuse if any are still unreviewed.
    counts = []
    for table in ("questions", "assumptions"):
        cur = await conn.execute(f"select count(*) from app.{table} where case_id = %s", (case_id,))  # noqa: S608
        found = await cur.fetchone()
        counts.append(int(found[0]) if found else 0)
        cur = await conn.execute(
            f"select count(*) from app.{table} where case_id = %s and status = 'suggested'",  # noqa: S608
            (case_id,),
        )
        suggested = await cur.fetchone()
        if suggested and int(suggested[0]) > 0:
            raise ApiError(
                "questions_not_reviewed",
                f"{int(suggested[0])} {table} still need reviewing.",
                409,
            )
    if counts[0] == 0:
        raise conflict("There are no questions to confirm.")
    await conn.execute(
        "update app.instruction_versions set locked_at = now(), locked_by = app.current_person_id() where id = %s",
        (latest["id"],),
    )
    await audit.record(conn, action="questions.locked", target=f"instruction_version:{latest['id']}", case_id=case_id)
    await focus.seed_issues_from_questions(conn, case_id, await _pack(request, conn, case_id))  # none still waiting
    await registry.enqueue(conn, case_id, "suggest_links")  # links are ready before the expert writes (slice D)
    return Confirmed(instruction_version_id=latest["id"], locked=True, questions=counts[0], assumptions=counts[1])


class ReadAgain(BaseModel):
    job_id: uuid.UUID


@router.post("/cases/{case_id}/questions/read-again", status_code=202, response_model=ReadAgain)
async def read_again(case_id: uuid.UUID, access: Upload, conn: DbConn) -> ReadAgain:
    """Queue the reading again after it failed; 409 while a reading is under way or nothing is left to read."""
    latest = await _latest(conn, case_id)
    if latest is None or not (latest["unread"] or await _issues_failed(conn, case_id, latest)):
        raise conflict("Every letter has been read.")
    if not latest["failed"]:
        raise conflict("The letter is still being read.")
    job_id = await registry.enqueue(conn, case_id, "extract_questions")
    await audit.record(conn, action="questions.read_again", target=f"job:{job_id}", case_id=case_id)
    return ReadAgain(job_id=job_id)


class NoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: NoteTopic
    question_ids: list[uuid.UUID] = Field(default_factory=list, max_length=60)


@router.post("/cases/{case_id}/instructing-party-notes/draft", response_model=NoteDraft)
async def draft_note(case_id: uuid.UUID, body: NoteRequest, access: Draft, conn: DbConn) -> NoteDraft:
    items: list[NoteItem] = []
    if body.question_ids:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "select id, number, para_ref, text_verbatim from app.questions where case_id = %s and id = any(%s)"
                " order by number",
                (case_id, body.question_ids),
            )
            rows = await cur.fetchall()
        if len(rows) != len(set(body.question_ids)):
            raise invalid("question_ids")
        items = [
            NoteItem(question_id=r["id"], number=r["number"], para_ref=r["para_ref"], text=r["text_verbatim"])
            for r in rows
        ]
    elif body.topic == "outside_expertise":
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "select id, number, para_ref, text_verbatim from app.questions where case_id = %s"
                " and outside_expertise order by number",
                (case_id,),
            )
            items = [
                NoteItem(question_id=r["id"], number=r["number"], para_ref=r["para_ref"], text=r["text_verbatim"])
                for r in await cur.fetchall()
            ]
    return await draft(conn, case_id, body.topic, items)


class LetterPages(BaseModel):
    page_count: int = Field(description="Pages in the letter of instruction.")


async def _letter_pages(
    request: Request, conn: DbConn, crypto: Crypto, case_id: uuid.UUID, version_id: uuid.UUID
) -> list[bytes]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select v.id, d.storage_path from app.instruction_versions v"
            " join app.documents d on d.id = v.document_id where v.id = %s and v.case_id = %s",
            (version_id, case_id),
        )
        row = await cur.fetchone()
    storage = request.app.state.storage
    if row is None or not row["storage_path"]:
        raise not_found()
    if storage is None:
        raise ApiError("unavailable", "Saving is not ready.", 503)
    verdict = await scan_verdict(conn, row["storage_path"])  # the same rule as the file download route
    if verdict is None:
        pending = ApiError("file_not_ready", "This file is still being checked. Please try again shortly.", 423)
        pending.headers = {"Retry-After": "5"}
        raise pending
    if not verdict:
        raise ApiError("file_blocked", "This file was blocked for safety and cannot be shown.", 409)
    document = await read_document(conn, storage, crypto, case_id, row["storage_path"])
    return await asyncio.to_thread(split_pages, document)


@router.get("/cases/{case_id}/instructions/{version_id}/pages", response_model=LetterPages)
async def letter_page_count(
    case_id: uuid.UUID, version_id: uuid.UUID, access: ViewContent, request: Request, conn: DbConn, crypto: Crypto
) -> LetterPages:
    pages = await _letter_pages(request, conn, crypto, case_id, version_id)
    return LetterPages(page_count=len(pages))


@router.get(
    "/cases/{case_id}/instructions/{version_id}/pages/{page_number}",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}, "description": "The page as a PNG picture."}},
)
async def letter_page_image(
    case_id: uuid.UUID,
    version_id: uuid.UUID,
    page_number: int,
    access: ViewContent,
    request: Request,
    conn: DbConn,
    crypto: Crypto,
) -> Response:
    pages = await _letter_pages(request, conn, crypto, case_id, version_id)
    if page_number < 1 or page_number > len(pages):
        raise not_found()
    png = await asyncio.to_thread(render_page, pages[page_number - 1])
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, no-store"})
