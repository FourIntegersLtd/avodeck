"""Small helpers shared by the slice E routes: access, the case's packs, encryption and lookups."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Annotated, NamedTuple

import psycopg
from fastapi import Depends, Request
from pydantic import BaseModel

from app.core import rate_limits
from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.facts import Fact, citable_facts
from app.core.crypto import CaseCrypto
from app.core.errors import ApiError
from app.core.http import DbConn
from app.core.packs import MergedPack, PackLibrary

Write = Annotated[CaseAccess, Depends(require_case_access("opinion.write"))]
View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]

# Questions an expert answers: confirmed as read, or confirmed with their own wording (slice C).
ANSWERABLE = ("confirmed", "edited")


def not_found() -> ApiError:
    return ApiError("not_found", "Not found.", 404)


def invalid(*fields: str) -> ApiError:
    return ApiError("invalid", "Check the highlighted fields.", 422, fields=list(fields))


def refused(exc: psycopg.Error) -> ApiError:
    """A change the database refuses (`app.refuse`, AV409) is 409; anything else is raised again."""
    if exc.sqlstate == "AV409":
        return ApiError("conflict", "This change is not allowed.", 409)
    raise exc


class PointFact(BaseModel):
    id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    kind: str
    value: str | None
    event_date: date | None


class QuestionHeader(BaseModel):
    """What the boards print about a question: its number, a short title, the kind (with the pack's label key)."""

    number: int
    short_title: str
    kind: str
    kind_label_key: str | None
    para_ref: str | None


_CLAUSE_END = re.compile(r"[,;:.?!](?:\s|$)|\s[-\u2013\u2014]\s")
SHORT_TITLE_MAX = 40


def short_title(text: str) -> str:
    """The first clause of a question, in at most 40 characters (cut at a word, ending "…"). Slice C may replace it."""
    first = _CLAUSE_END.split(" ".join(text.split()), maxsplit=1)[0].strip()
    if len(first) <= SHORT_TITLE_MAX:
        return first
    return first[: SHORT_TITLE_MAX - 1].rsplit(" ", 1)[0].rstrip() + "\u2026"


def short_titles(texts: list[str]) -> list[str]:
    """`short_title` of each. Where two come out alike, those are named from where their words part (A-12);
    "" where they do not part, so the screen says the question's number."""
    titles = [short_title(t) for t in texts]
    for shared in {t for t in titles if titles.count(t) > 1}:
        group = [i for i, t in enumerate(titles) if t == shared]
        words = [texts[i].split() for i in group]
        same = 0
        while all(len(w) > same for w in words) and len({w[same].casefold() for w in words}) == 1:
            same += 1
        for i, w in zip(group, words, strict=True):
            rest = short_title(" ".join(w[same:]))
            titles[i] = rest[:1].upper() + rest[1:]
    return titles


class AskedQuestion(NamedTuple):
    """The columns of a question the writing screens use, read together."""

    number: int
    kind: str
    text: str
    para_ref: str | None
    outside_expertise: bool

    def header(self, pack: MergedPack) -> QuestionHeader:
        labels = {str(q["key"]): q.get("label_key") for q in pack.question_types()}
        return QuestionHeader(
            number=self.number,
            short_title=short_title(self.text),
            kind=self.kind,
            kind_label_key=labels.get(self.kind),
            para_ref=self.para_ref,
        )


async def asked_question(conn: DbConn, case_id: uuid.UUID, question_id: uuid.UUID) -> AskedQuestion:
    """The question; 404 unless it is the case's and confirmed (an unconfirmed question has no opinion yet)."""
    cur = await conn.execute(
        "select number, kind, coalesce(confirmed_text, text_verbatim), para_ref, outside_expertise"
        " from app.questions where id = %s and case_id = %s and status = any(%s)",
        (question_id, case_id, list(ANSWERABLE)),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    return AskedQuestion(*row)


class Queued(BaseModel):
    job_id: uuid.UUID


def _crypto(request: Request) -> CaseCrypto:
    crypto: CaseCrypto | None = request.app.state.crypto
    if crypto is None:
        raise ApiError("unavailable", "Saving is not ready.", 503)
    return crypto


Crypto = Annotated[CaseCrypto, Depends(_crypto)]


async def case_pack(request: Request, conn: DbConn, case_id: uuid.UUID) -> MergedPack:
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    library: PackLibrary = request.app.state.packs
    return library.combine(*row)


async def require_question(conn: DbConn, case_id: uuid.UUID, question_id: uuid.UUID) -> None:
    """404 unless the question is the case's and confirmed (an unconfirmed question has no opinion yet)."""
    cur = await conn.execute(
        "select 1 from app.questions where id = %s and case_id = %s and status = any(%s)",
        (question_id, case_id, list(ANSWERABLE)),
    )
    if await cur.fetchone() is None:
        raise not_found()


async def citable(request: Request, conn: DbConn, case_id: uuid.UUID) -> list[Fact]:
    """The facts an opinion may cite: slice B's read log decides which pages count (fail closed)."""
    reads = getattr(request.app.state, "page_reads", None)
    return await citable_facts(conn, case_id, reads, lambda: _crypto(request))


async def hold_facts(conn: DbConn, case_id: uuid.UUID, fact_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Lock these facts until the request ends, so no check is undone between reading `citable` and writing.

    Call it before `citable`. Returns the ids that are facts of this case.
    """
    cur = await conn.execute(
        "select id from app.facts where case_id = %s and id = any(%s) order by id for share",
        (case_id, list(fact_ids)),
    )
    return {r[0] for r in await cur.fetchall()}


# Calls that ask a model are dearer than the app's default per-endpoint limit (`API_RATE_PER_MINUTE`): a person
# may make this many per minute to each (the lesser of this and the default). It reads the count the app already
# keeps per person and endpoint, so it is off wherever that limit is off (0).
MODEL_CALLS_PER_MINUTE = 30


async def limit_model_calls(request: Request, conn: DbConn) -> None:
    """429 `slow_down` when this person has made `MODEL_CALLS_PER_MINUTE` requests to this route this minute."""
    default = int(getattr(request.app.state, "api_rate_per_minute", 0))
    if default <= 0:
        return
    route = request.scope["route"]
    await rate_limits.check(conn, f"{request.method} {route.path_format}", min(MODEL_CALLS_PER_MINUTE, default))
