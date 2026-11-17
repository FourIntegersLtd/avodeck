"""Screen 16: the named expert's own words for each report section that is not an opinion.

Opinions are written on screen 15, declarations come from the jurisdiction pack and the generated
appendices from Avodeck, so only the other pack sections and appendices are written here (422 otherwise).
Words are sealed under the case key; every saved body is kept with who and when (PV-12). Citations have the
opinion shape, every `[[cite:n]]` marker matches one citation and every citation must be a citable fact's own
words (409 `not_citable`, rule 2). The first save needs no If-Match; later saves name the version they replace
(428 without, 412 if stale).

Clips (decision 0040, flag `clips`): a section also carries `clip_refs`; every `[[clip:n]]` is alone on its line and
names the n-th ref, every ref is a clip of this case (409 `clip_markers` with the problems as codes and numbers, 409
`clip_unknown` with the position of the first ref that is not). Removed clips can still be placed and kept. With the
flag off, the refs sent are ignored and the ones stored stay (as slice E does for an opinion), so a save never loses
pictures placed earlier; a section with no refs is looked at no differently than before.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated

from fastapi import Header, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.core import audit
from app.core.contracts.citations import Citation, markers, quote_within
from app.core.contracts.clips import ClipRef, clip_problems, known_clips
from app.core.contracts.facts import citable_facts
from app.core.errors import ApiError
from app.core.http import DbConn, etag, stale
from app.features.report.assemble import SECTION_PURPOSE, writable_keys
from app.features.report.common import Crypto, Pack, Reads, View, Write, invalid, not_found
from app.features.report.router import router

_ETAG = re.compile(r'(?:W/)?"(\d+)"')


class SectionText(BaseModel):
    key: str
    body: str
    citations: list[Citation]
    clip_refs: list[ClipRef] = Field(default_factory=list)
    version: int


class SectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(max_length=50_000)
    citations: list[Citation] = Field(default_factory=list, max_length=500)
    clip_refs: list[ClipRef] = Field(default_factory=list, max_length=100)


@router.get("/cases/{case_id}/report/sections/{key}", response_model=SectionText)
async def section(
    case_id: uuid.UUID, key: str, access: View, conn: DbConn, crypto: Crypto, response: Response
) -> SectionText:
    cur = await conn.execute(
        "select body, citation_refs, version, clip_refs from app.report_section_texts"
        " where case_id = %s and section = %s",
        (case_id, key),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    body = (await crypto.decrypt(conn, case_id, bytes(row[0]), purpose=SECTION_PURPOSE)).decode()
    response.headers["ETag"] = etag(row[2])
    return SectionText(
        key=key,
        body=body,
        citations=[Citation.model_validate(c) for c in row[1]],
        clip_refs=[ClipRef.model_validate(c) for c in row[3]],
        version=row[2],
    )


@router.put("/cases/{case_id}/report/sections/{key}", response_model=SectionText)
async def save_section(
    case_id: uuid.UUID,
    key: str,
    saving: SectionIn,
    access: Write,
    conn: DbConn,
    crypto: Crypto,
    pack: Pack,
    reads: Reads,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> SectionText:
    if key not in writable_keys(pack):
        raise invalid("key")
    if sorted(set(markers(saving.body))) != list(range(1, len(saving.citations) + 1)):
        raise invalid("citations")
    citable = {f.id: f for f in await citable_facts(conn, case_id, reads)}
    for position, citation in enumerate(saving.citations, start=1):
        fact = citable.get(citation.fact_id)
        if fact is None or fact.page_id != citation.page_id or not quote_within(citation.quote_verbatim, fact.value):
            raise ApiError(
                "not_citable", "Only checked facts on pages you have read can be cited.", 409, citation=position
            )
    clips_on = await _check_clips(conn, case_id, saving)
    cur = await conn.execute(
        "select version, clip_refs from app.report_section_texts where case_id = %s and section = %s for update",
        (case_id, key),
    )
    row = await cur.fetchone()
    if not clips_on:  # flag off: what was sent is ignored and the refs saved earlier stay
        stored = [ClipRef.model_validate(c) for c in row[1]] if row is not None else []
        saving = saving.model_copy(update={"clip_refs": stored})
    if row is not None:
        if not if_match:
            raise ApiError("precondition_required", "Send If-Match with the ETag you last read.", 428)
        match = _ETAG.fullmatch(if_match.strip())
        if match is None or int(match.group(1)) != row[0]:
            raise stale()
    sealed = await crypto.encrypt(conn, case_id, saving.body.encode(), purpose=SECTION_PURPOSE)
    refs = Jsonb([c.model_dump(mode="json") for c in saving.citations])
    clips = Jsonb([c.model_dump(mode="json") for c in saving.clip_refs])
    if row is None:
        cur = await conn.execute(
            "insert into app.report_section_texts (case_id, section, body, citation_refs, clip_refs)"
            " values (%s, %s, %s, %s, %s) returning version",
            (case_id, key, sealed, refs, clips),
        )
    else:
        cur = await conn.execute(
            "update app.report_section_texts set body = %s, citation_refs = %s, clip_refs = %s, version = version + 1,"
            " updated_by = app.current_person_id(), updated_at = now() where case_id = %s and section = %s"
            " returning version",
            (sealed, refs, clips, case_id, key),
        )
    saved = await cur.fetchone()
    assert saved is not None
    # Every saved body is kept by a trigger (`report_section_versions`); the save itself is audited, without words.
    await audit.record(conn, action="report.section_saved", target=f"report_section:{key}:{saved[0]}", case_id=case_id)
    response.headers["ETag"] = etag(saved[0])
    return SectionText(
        key=key, body=saving.body, citations=saving.citations, clip_refs=saving.clip_refs, version=saved[0]
    )


async def _check_clips(conn: DbConn, case_id: uuid.UUID, saving: SectionIn) -> bool:
    """Whether the flag is on. If so, markers and refs agree and every ref is a clip of this case. With it off nothing
    about clips is looked at: the save keeps the refs already stored."""
    cur = await conn.execute("select app.case_expert_flag(%s, 'clips')", (case_id,))
    flag = await cur.fetchone()
    if not (flag and flag[0]):
        return False
    problems = clip_problems(saving.body, saving.clip_refs)
    if problems:
        raise ApiError(
            "clip_markers",
            "The pictures placed in the text and the pictures listed do not match.",
            409,
            problems=[p.model_dump() for p in problems],
        )
    found = await known_clips(conn, case_id, [r.clip_id for r in saving.clip_refs])
    for position, ref in enumerate(saving.clip_refs, start=1):
        if ref.clip_id not in found:
            raise ApiError("clip_unknown", "That picture is not from this case.", 409, clip=position)
    return True
