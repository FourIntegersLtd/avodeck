"""Screen 15: the expert's opinion on one question (architecture 5.2, slice E brief, scenario S9).

The text is the expert's own (rule 1), stored encrypted under the case key. Citations follow the
citation rule (`citations.py`). Saves take If-Match with the opinion's version (`"0"` before the
first save); a window that has fallen behind gets 412 `stale` carrying what it sent (`yours`) and
what is saved (`saved`), and the screen asks which to keep. The database keeps every save as a
version (migration 0502); restoring one saves it again as a new version. Every save runs the pattern
check again (`lint_regex`): its open warnings are replaced, the model's stay while their words are still
in their sentence, and all are returned with the opinion.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from fastapi import Request, Response
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.core.contracts.clips import ClipRef, clip_problems, known_clips
from app.core.contracts.facts import Fact
from app.core.contracts.opinions import TEST_TEXT_PURPOSE
from app.core.errors import ApiError
from app.core.http import DbConn, IfMatch, etag
from app.core.packs import MergedPack
from app.features.write.answering import asked_of, has_words, views_for
from app.features.write.citations import Citation, changed_citations, check_citations, cleaned_quotes, stamp_versions
from app.features.write.common import (
    Crypto,
    View,
    Write,
    case_pack,
    citable,
    hold_facts,
    invalid,
    not_found,
    require_question,
)
from app.features.write.lint_regex import lint, sentences, without_clip_lines
from app.features.write.lint_store import (
    BODY,
    LintCheck,
    LintIssueOut,
    checks_for,
    dismissed_issues,
    lint_purpose,
    open_issues,
)
from app.features.write.quotes import locate, same_words
from app.features.write.router import router

TEST_TEXT = TEST_TEXT_PURPOSE


class OpinionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(max_length=100_000)
    citation_refs: list[Citation] = Field(default_factory=list, max_length=500)
    clip_refs: list[ClipRef] = Field(default_factory=list, max_length=200)
    view: str | None = Field(default=None, max_length=40)
    provisional: bool = False
    test_text: str | None = Field(default=None, max_length=2000)


class OpinionOut(BaseModel):
    id: uuid.UUID
    question_id: uuid.UUID
    body: str
    citation_refs: list[Citation]
    cited_pages: dict[str, int] = Field(default_factory=dict)  # page id -> page number (N-015)
    clip_refs: list[ClipRef] = Field(default_factory=list)
    view: str | None
    provisional: bool
    test_text: str | None = None
    restored_from: int | None
    version: int
    updated_at: datetime
    lint: list[LintIssueOut] = Field(default_factory=list)
    checks: list[LintCheck] = Field(default_factory=list)
    not_run: list[str] = Field(default_factory=list)
    changed_citations: list[int] = Field(default_factory=list)
    stale: bool = False


class OpinionVersion(BaseModel):
    version_no: int
    body: str
    citation_refs: list[Citation]
    clip_refs: list[ClipRef] = Field(default_factory=list)
    view: str | None
    provisional: bool
    test_text: str | None = None
    restored_from: int | None
    saved_by: uuid.UUID | None
    saved_at: datetime


class OpinionVersions(BaseModel):
    versions: list[OpinionVersion]
    cited_pages: dict[str, int] = Field(default_factory=dict)  # page id -> page number (N-015)


async def decrypt_body(conn: DbConn, crypto: Crypto, case_id: uuid.UUID, blob: Any) -> str:
    return (await crypto.decrypt(conn, case_id, bytes(blob), purpose=BODY)).decode()


async def _test_text(conn: DbConn, crypto: Crypto, case_id: uuid.UUID, blob: Any) -> str | None:
    if blob is None:
        return None
    return (await crypto.decrypt(conn, case_id, bytes(blob), purpose=TEST_TEXT)).decode()


async def _cited_pages(conn: DbConn, refs: Sequence[Citation]) -> dict[str, int]:
    """The page number of every cited page, so the screen can name a citation whose fact it no longer lists."""
    cur = await conn.execute(
        "select id, bundle_page_no from app.pages where id = any(%s) and bundle_page_no is not null",
        (list({r.page_id for r in refs}),),
    )
    return {str(page_id): page_no for page_id, page_no in await cur.fetchall()}


async def opinion_out(
    conn: DbConn, crypto: Crypto, row: dict[str, Any], citable_now: Sequence[Fact] | None = None
) -> OpinionOut:
    """The saved opinion; with the citable facts, the citations whose fact changed since (and `stale`)."""
    case_id = row["case_id"]
    out = OpinionOut(
        **{
            **row,
            "body": await decrypt_body(conn, crypto, case_id, row["body"]),
            "test_text": await _test_text(conn, crypto, case_id, row["test_text"]),
        }
    )
    out.cited_pages = await _cited_pages(conn, out.citation_refs)
    if citable_now is not None:
        out.changed_citations = changed_citations(out.citation_refs, citable_now)
        out.stale = bool(out.changed_citations)
    return out


async def _current(
    conn: DbConn, case_id: uuid.UUID, *, question_id: uuid.UUID | None = None, opinion_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    column, value = ("question_id", question_id) if opinion_id is None else ("id", opinion_id)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            f"select * from app.opinions where case_id = %s and {column} = %s for update",  # noqa: S608
            (case_id, value),
        )
        return await cur.fetchone()


async def _check_clips(conn: DbConn, case_id: uuid.UUID, saving: OpinionIn) -> None:
    """Clips (decision 0040): the markers and `clip_refs` agree (409 `clip_markers`, naming the `reason` and the
    `marker` of the first problem, and `problems` listing every one as `{code, marker}`, the shape the report slice
    answers), and every ref is a clip of this case, removed ones included (409 `clip_unknown`, naming only its
    position in the list). Never the text or an id."""
    problems = clip_problems(saving.body, saving.clip_refs)
    if problems:
        raise ApiError(
            "clip_markers",
            "The pictures in the text do not match.",
            409,
            reason=problems[0].code,
            marker=problems[0].marker,
            problems=[p.model_dump() for p in problems],
        )
    known = await known_clips(conn, case_id, [r.clip_id for r in saving.clip_refs])
    for position, ref in enumerate(saving.clip_refs, start=1):
        if ref.clip_id not in known:
            raise ApiError("clip_unknown", "A picture in the text is not one of this case's.", 409, clip=position)


async def _offered(conn: DbConn, pack: MergedPack, question_id: uuid.UUID, saving: OpinionIn) -> OpinionIn:
    """The save without a view this question's kind is not offered (an earlier save or version may carry one)."""
    kind, outside = await asked_of(conn, question_id)
    codes = {v["code"] for v in views_for(pack, kind, outside=outside)}
    return saving if saving.view in codes else saving.model_copy(update={"view": None})


async def _check(
    request: Request,
    conn: DbConn,
    case_id: uuid.UUID,
    saving: OpinionIn,
    kept: Sequence[Citation],
) -> tuple[MergedPack, list[Fact]]:
    pack = await case_pack(request, conn, case_id)
    if saving.view is not None and saving.view not in {v["code"] for v in pack.opinion_views()}:
        raise invalid("view")
    await hold_facts(conn, case_id, [c.fact_id for c in saving.citation_refs])
    facts = await citable(request, conn, case_id)
    check_citations(saving.body, saving.citation_refs, facts, kept)
    await _check_clips(conn, case_id, saving)
    return pack, facts


def _saved_refs(row: dict[str, Any] | None) -> list[Citation]:
    return [] if row is None else [Citation.model_validate(c) for c in row["citation_refs"]]


async def _relint(
    conn: DbConn, crypto: Crypto, row: dict[str, Any], body: str, pack: MergedPack, facts: Sequence[Fact]
) -> OpinionOut:
    """Replace the pattern check's open warnings on the saved text and drop the model's whose words are
    no longer in their sentence; the opinion with them."""
    case_id, opinion_id = row["case_id"], row["id"]
    await conn.execute(
        "delete from app.lint_issues where opinion_id = %s and status = 'open' and source = 'regex'", (opinion_id,)
    )
    said = sentences(body)
    for warned in await open_issues(conn, crypto, case_id, opinion_id, body=body):
        index = warned.sentence_index
        words = [(str(n), w) for n, w in enumerate(said[index].split())] if index < len(said) else []
        if locate(warned.words, words) is None:
            await conn.execute("delete from app.lint_issues where id = %s and status = 'open'", (warned.id,))
    dismissed = await dismissed_issues(conn, crypto, case_id, opinion_id)
    for issue in lint(body, pack.loaded_language()):
        if any(t == issue.type and same_words(w, issue.words) for t, w in dismissed):
            continue
        sealed = await crypto.encrypt(conn, case_id, issue.words.encode(), purpose=lint_purpose(opinion_id))
        await conn.execute(
            "insert into app.lint_issues (case_id, opinion_id, opinion_version, sentence_index, type, words, source)"
            " values (%s, %s, %s, %s, %s, %s, 'regex')",
            (case_id, opinion_id, row["version"], issue.sentence_index, issue.type, sealed),
        )
    out = await opinion_out(conn, crypto, row, facts)
    out.lint = await open_issues(conn, crypto, case_id, opinion_id, body=out.body)
    out.checks = checks_for(out.lint, written=bool(without_clip_lines(out.body).strip()))
    return out


async def _write(
    conn: DbConn,
    crypto: Crypto,
    case_id: uuid.UUID,
    question_id: uuid.UUID,
    current: dict[str, Any] | None,
    saving: OpinionIn,
    restored_from: int | None = None,
) -> dict[str, Any]:
    values = {
        "body": await crypto.encrypt(conn, case_id, saving.body.encode(), purpose=BODY),
        "refs": Jsonb([c.model_dump(mode="json") for c in saving.citation_refs]),
        "clips": Jsonb([c.model_dump(mode="json") for c in saving.clip_refs]),
        "view": saving.view,
        "has_words": has_words(saving.body),
        "provisional": saving.provisional,
        "test_text": None
        if saving.test_text is None
        else await crypto.encrypt(conn, case_id, saving.test_text.encode(), purpose=TEST_TEXT),
        "restored_from": restored_from,
    }
    async with conn.cursor(row_factory=dict_row) as cur:
        if current is None:
            await cur.execute(
                "insert into app.opinions"
                " (case_id, question_id, body, citation_refs, clip_refs, view, provisional, test_text, restored_from,"
                " has_words)"
                " values (%(case)s, %(question)s, %(body)s, %(refs)s, %(clips)s, %(view)s, %(provisional)s,"
                " %(test_text)s, %(restored_from)s, %(has_words)s)"
                " returning *",
                {**values, "case": case_id, "question": question_id},
            )
        else:
            await cur.execute(
                "update app.opinions set body = %(body)s, citation_refs = %(refs)s, clip_refs = %(clips)s,"
                " view = %(view)s, provisional = %(provisional)s, test_text = %(test_text)s,"
                " restored_from = %(restored_from)s, has_words = %(has_words)s"
                " where id = %(id)s returning *",
                {**values, "id": current["id"]},
            )
        row = await cur.fetchone()
    assert row is not None
    return row


async def _stale(conn: DbConn, crypto: Crypto, current: dict[str, Any] | None, yours: OpinionIn) -> ApiError:
    saved = None if current is None else (await opinion_out(conn, crypto, current)).model_dump(mode="json")
    return ApiError(
        "stale",
        "Someone else changed this first. Choose which version to keep.",
        412,
        yours=yours.model_dump(mode="json"),
        saved=saved,
    )


@router.put("/cases/{case_id}/questions/{question_id}/opinion", response_model=OpinionOut)
async def save_opinion(
    case_id: uuid.UUID,
    question_id: uuid.UUID,
    saving: OpinionIn,
    if_match: IfMatch,
    request: Request,
    response: Response,
    access: Write,
    conn: DbConn,
    crypto: Crypto,
) -> OpinionOut:
    """Autosave: the expert's text, citations, view and provisional flag. Every save is kept as a version."""
    await require_question(conn, case_id, question_id)
    current = await _current(conn, case_id, question_id=question_id)
    if (0 if current is None else current["version"]) != if_match:
        raise await _stale(conn, crypto, current, saving)
    saving = saving.model_copy(update={"citation_refs": cleaned_quotes(saving.citation_refs)})
    kept = _saved_refs(current)
    pack, facts = await _check(request, conn, case_id, saving, kept)
    saving = await _offered(conn, pack, question_id, saving)
    saving = saving.model_copy(update={"citation_refs": stamp_versions(saving.citation_refs, facts, kept)})
    try:
        async with conn.transaction():
            row = await _write(conn, crypto, case_id, question_id, current, saving)
    except UniqueViolation:
        raise await _stale(conn, crypto, await _current(conn, case_id, question_id=question_id), saving) from None
    response.headers["ETag"] = etag(row["version"])
    return await _relint(conn, crypto, row, saving.body, pack, facts)


@router.get("/cases/{case_id}/opinions/{opinion_id}/versions", response_model=OpinionVersions)
async def opinion_versions(
    case_id: uuid.UUID,
    opinion_id: uuid.UUID,
    access: View,
    conn: DbConn,
    crypto: Crypto,
) -> OpinionVersions:
    """Every saved version of the opinion, newest first."""
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select * from app.opinion_versions where case_id = %s and opinion_id = %s order by version_no desc",
            (case_id, opinion_id),
        )
        rows = await cur.fetchall()
    if not rows:
        raise not_found()
    cited = [Citation.model_validate(c) for r in rows for c in r["citation_refs"]]
    return OpinionVersions(
        cited_pages=await _cited_pages(conn, cited),
        versions=[
            OpinionVersion(
                **{
                    k: r[k]
                    for k in (
                        "version_no",
                        "citation_refs",
                        "clip_refs",
                        "view",
                        "provisional",
                        "restored_from",
                        "saved_by",
                    )
                },
                body=await decrypt_body(conn, crypto, case_id, r["body"]),
                test_text=await _test_text(conn, crypto, case_id, r["test_text"]),
                saved_at=r["created_at"],
            )
            for r in rows
        ],
    )


@router.post("/cases/{case_id}/opinions/{opinion_id}/versions/{version_no}/restore", response_model=OpinionOut)
async def restore_version(
    case_id: uuid.UUID,
    opinion_id: uuid.UUID,
    version_no: int,
    if_match: IfMatch,
    request: Request,
    response: Response,
    access: Write,
    conn: DbConn,
    crypto: Crypto,
) -> OpinionOut:
    """Save an earlier version again as the newest one; the earlier version is not changed."""
    current = await _current(conn, case_id, opinion_id=opinion_id)
    if current is None:
        raise not_found()
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "select * from app.opinion_versions where opinion_id = %s and version_no = %s", (opinion_id, version_no)
        )
        old = await cur.fetchone()
    if old is None:
        raise not_found()
    restoring = OpinionIn(
        body=await decrypt_body(conn, crypto, case_id, old["body"]),
        citation_refs=old["citation_refs"],
        clip_refs=old["clip_refs"],
        view=old["view"],
        provisional=old["provisional"],
        test_text=await _test_text(conn, crypto, case_id, old["test_text"]),
    )
    if current["version"] != if_match:
        raise await _stale(conn, crypto, current, restoring)
    pack, facts = await _check(request, conn, case_id, restoring, restoring.citation_refs)
    restoring = await _offered(conn, pack, current["question_id"], restoring)
    row = await _write(conn, crypto, case_id, current["question_id"], current, restoring, restored_from=version_no)
    response.headers["ETag"] = etag(row["version"])
    return await _relint(conn, crypto, row, restoring.body, pack, facts)
