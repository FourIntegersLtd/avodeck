"""Screen 16: build the report, what was built, the citation style and required contents, the preview pages
and the methodology appendix.

`POST .../report/build` queues `build_report` (202). `GET .../report` gives the newest version with how it
was built, every version newest first, the sections in the order the report uses (the expert's template)
and the jurisdiction pack's required contents with the ones the expert has ticked. Settings carry a
version: no settings row is version 1 (the defaults). Changing the citation style rebuilds (202 with the
job); ticking required contents is the named expert's own judgement (`opinion.write`).
Once the main report is served (or withdrawn) build, final check and sign return 409 `served_use_supplementary`
(rule 8): corrections go through the supplementary report (screen 21b).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.contracts import profile
from app.core.contracts.reports import AFTER_SERVING_TYPES
from app.core.contracts.step_meters import answered_count
from app.core.errors import ApiError
from app.core.http import DbConn, IfMatch, etag, release_connection, stale
from app.core.jobs import registry
from app.features.report.assemble import (
    GENERATED,
    OPINION,
    PARAGRAPH_PURPOSE,
    REVIEW_SCOPE,
    ai_tasks_used,
    builder_version,
    methodology,
    pack_file,
    review_scope_active,
    section_keys,
    template_order,
)
from app.features.report.checks import built_sections, found_in
from app.features.report.common import (
    Build,
    Crypto,
    Pack,
    Queued,
    Reads,
    Storage,
    View,
    invalid,
    is_served,
    not_found,
    refuse_if_served,
)
from app.features.report.pdf_out import page_png
from app.features.report.router import router

CitationStyle = Literal["page", "paragraph"]


class VersionOut(BaseModel):
    id: uuid.UUID
    version_no: int
    type: str
    display_name: str
    status: str
    created_at: datetime
    citation_style: str | None = None
    template_fallback: bool | None = None
    page_count: int | None = None
    title: str | None = None


class SectionOut(BaseModel):
    key: str
    generated: bool
    written: bool
    done: int | None = None
    total: int | None = None


class ChecklistItem(BaseModel):
    key: str
    text: str | None = None
    text_key: str | None = None
    done: bool
    automatic: bool = False  # worked out from what the built report contains, so there is nothing to tick
    section: str | None = None  # where an automatic part is found


class Checklist(BaseModel):
    rule_ref: str
    items: list[ChecklistItem]
    done: int = 0
    total: int = 0


class ReportOut(BaseModel):
    version: VersionOut | None
    versions: list[VersionOut]
    sections: list[SectionOut]
    checklist: Checklist
    court_track_label: str | None = None
    locked: bool = False
    older_wording: bool = False  # the draft was built with wording or a layout Avodeck has since changed (FR-08)


class SettingsOut(BaseModel):
    citation_style: CitationStyle
    addressed: list[str]
    version: int
    job_id: uuid.UUID | None = None


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_style: CitationStyle | None = None
    addressed: list[str] | None = Field(default=None, max_length=100)


class TaskOut(BaseModel):
    task_id: str
    model_id: str
    region: str
    prompt_version: str
    calls: int
    first_at: datetime
    last_at: datetime


class MethodologyOut(BaseModel):
    pages_read: int
    pages_total: int
    pages_set_aside: int
    incomplete: list[str]
    tasks: list[TaskOut]


_VERSIONS = (
    "select v.id, v.version_no, v.type, v.display_name, v.status, v.created_at, b.citation_style,"
    " b.template_fallback, b.page_count, b.builder_version from app.report_versions v"
    " left join app.report_builds b on b.report_version_id = v.id where v.case_id = %s order by v.version_no desc"
)


async def _settings(conn: DbConn, case_id: uuid.UUID, *, lock: bool = False) -> tuple[str, list[str], int, bool]:
    cur = await conn.execute(
        "select citation_style, addressed_contents, version from app.report_settings where case_id = %s"
        + (" for update" if lock else ""),
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return "page", [], 1, False
    return str(row[0]), list(row[1]), int(row[2]), True


@router.post("/cases/{case_id}/report/build", status_code=202, response_model=Queued)
async def build_report(case_id: uuid.UUID, access: Build, conn: DbConn) -> Queued:
    await refuse_if_served(conn, case_id)
    return Queued(job_id=await registry.enqueue(conn, case_id, "build_report"))


async def _scope_built(conn: DbConn, case_id: uuid.UUID) -> bool:
    """Whether the latest built report holds the "What I reviewed" appendix. A draft built before the issues were
    confirmed does not, so its section is still to do (FR-10)."""
    cur = await conn.execute(
        "select exists (select 1 from app.report_paragraphs p where p.section = %s and p.report_version_id ="
        " (select v.id from app.report_versions v where v.case_id = %s and exists"
        " (select 1 from app.report_paragraphs q where q.report_version_id = v.id)"
        " order by v.version_no desc limit 1))",
        (REVIEW_SCOPE, case_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def _scope_shown(conn: DbConn, case_id: uuid.UUID) -> bool:
    """Whether the "What I reviewed" appendix is part of the report on screen. A signed, served or withdrawn latest
    version (or any version once the main report is served) shows exactly what was sealed in its files, whatever the
    flag says now (rule 8): the appendix only if it was stored. A draft shows it while the flag and a confirmed focus
    are on."""
    cur = await conn.execute(
        "select v.status, exists (select 1 from app.report_paragraphs p where p.section = %s"
        " and p.report_version_id = v.id) from app.report_versions v"
        " where v.case_id = %s and exists (select 1 from app.report_paragraphs q where q.report_version_id = v.id)"
        " order by v.version_no desc limit 1",
        (REVIEW_SCOPE, case_id),
    )
    row = await cur.fetchone()
    if row is not None and (row[0] in ("locked", "served", "withdrawn") or await is_served(conn, case_id)):
        return bool(row[1])
    return await review_scope_active(conn, case_id) is not None


@router.get("/cases/{case_id}/report", response_model=ReportOut)
async def report(case_id: uuid.UUID, access: View, conn: DbConn, pack: Pack, crypto: Crypto) -> ReportOut:
    cur = await conn.execute(_VERSIONS, (case_id,))
    rows = await cur.fetchall()
    versions = [
        VersionOut(
            id=r[0],
            version_no=r[1],
            type=r[2],
            display_name=r[3],
            status=r[4],
            created_at=r[5],
            citation_style=r[6],
            template_fallback=r[7],
            page_count=r[8],
        )
        for r in rows
    ]
    newest = versions[0] if versions else None
    # only a draft of this slice's own report can be built again: a locked version stays as it was signed
    draft = newest is not None and newest.status == "draft" and newest.type not in AFTER_SERVING_TYPES
    cur = await conn.execute("select section from app.report_section_texts where case_id = %s", (case_id,))
    written = {r[0] for r in await cur.fetchall()}
    template = await profile.report_template(conn, case_id)
    order = template_order(section_keys(pack), template)
    served = await is_served(conn, case_id)
    if await _scope_shown(conn, case_id):
        # generated from the read log; the expert cannot write in it
        order.append(REVIEW_SCOPE)
    scope_built = REVIEW_SCOPE in order and await _scope_built(conn, case_id)
    _, addressed, _, _ = await _settings(conn, case_id)
    answered, total = await answered_count.get()(conn, crypto, case_id, pack)
    checklist = pack.compliance_checklist()
    cur = await conn.execute("select label, court_track from app.cases where id = %s", (case_id,))
    label, track = await cur.fetchone() or ("", None)
    report_name = pack_file(pack, "report_sections.yaml").get("report_name")
    for version in versions:
        version.title = f"{report_name}: {label}" if report_name and label else version.display_name
    tracks = pack.vocabulary.get("court_tracks")
    track_label = (tracks.get(track) if isinstance(tracks, dict) else None) or track
    found = found_in(pack)
    cur = await conn.execute(
        "select section, text from app.report_paragraphs where report_version_id = %s and section = any(%s)",
        (versions[0].id if versions else None, list(set(found.values()))),
    )
    built = built_sections(
        [
            (s, (await crypto.decrypt(conn, case_id, bytes(t), purpose=PARAGRAPH_PURPOSE)).decode())
            for s, t in await cur.fetchall()
        ]
    )
    items = [
        ChecklistItem(
            key=i["key"],
            text=i.get("text"),
            text_key=i.get("text_key"),
            done=found[i["key"]] in built if i["key"] in found else i["key"] in addressed,
            automatic=i["key"] in found,
            section=found.get(i["key"]),
        )
        for i in checklist["items"]
    ]
    return ReportOut(
        court_track_label=track_label,
        locked=served,
        older_wording=draft and not served and rows[0][9] != builder_version(pack),
        version=versions[0] if versions else None,
        versions=versions,
        sections=[
            SectionOut(
                key=k,
                generated=scope_built if k == REVIEW_SCOPE else k in GENERATED,
                written=k in written,
                done=answered if k == OPINION else None,
                total=total if k == OPINION else None,
            )
            for k in order
        ],
        checklist=Checklist(
            rule_ref=str(checklist["rule_ref"]),
            items=items,
            done=sum(1 for i in items if i.done),
            total=len(items),
        ),
    )


@router.get("/cases/{case_id}/report/settings", response_model=SettingsOut)
async def settings(case_id: uuid.UUID, access: View, conn: DbConn, response: Response) -> SettingsOut:
    style, addressed, version, _ = await _settings(conn, case_id)
    response.headers["ETag"] = etag(version)
    return SettingsOut(citation_style=style, addressed=addressed, version=version)  # type: ignore[arg-type]


@router.patch("/cases/{case_id}/report/settings", response_model=SettingsOut)
async def change_settings(
    case_id: uuid.UUID,
    change: SettingsIn,
    if_match: IfMatch,
    access: Build,
    conn: DbConn,
    pack: Pack,
    response: Response,
) -> SettingsOut:
    style, addressed, version, exists = await _settings(conn, case_id, lock=True)
    if if_match != version:
        raise stale()
    if change.addressed is not None:
        if "opinion.write" not in access.allowed_actions:
            raise ApiError("forbidden", "You cannot do that on this case.", 403)
        known = {i["key"] for i in pack.compliance_checklist()["items"]}
        if not set(change.addressed) <= known:
            raise invalid("addressed")
        addressed = [k for k in dict.fromkeys(change.addressed)]
    rebuild = change.citation_style is not None and change.citation_style != style
    style = change.citation_style or style
    if exists:
        cur = await conn.execute(
            "update app.report_settings set citation_style = %s, addressed_contents = %s, version = version + 1,"
            " updated_at = now() where case_id = %s returning version",
            (style, addressed, case_id),
        )
    else:
        cur = await conn.execute(
            "insert into app.report_settings (case_id, citation_style, addressed_contents, version)"
            " values (%s, %s, %s, 2) returning version",
            (case_id, style, addressed),
        )
    row = await cur.fetchone()
    assert row is not None
    out = SettingsOut(citation_style=style, addressed=addressed, version=int(row[0]))  # type: ignore[arg-type]
    if rebuild:
        out.job_id = await registry.enqueue(conn, case_id, "build_report")
        response.status_code = 202
    response.headers["ETag"] = etag(out.version)
    return out


@router.get(
    "/cases/{case_id}/report/preview/{page}",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
async def preview(
    case_id: uuid.UUID, page: int, access: View, request: Request, conn: DbConn, crypto: Crypto, storage: Storage
) -> Response:
    cur = await conn.execute(
        "select pdf_path from app.report_versions where case_id = %s and pdf_path is not null"
        " order by version_no desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    path = row[0]
    key = await crypto.key(conn, case_id)
    await release_connection(request)  # fetching and drawing take a while: no connection meanwhile
    pdf = await crypto.open_with(key, case_id, await storage.get(path), purpose=path)
    image = await asyncio.to_thread(page_png, pdf, page)  # off the event loop, so no other request waits for it
    if image is None:
        raise not_found()
    return Response(image, media_type="image/png", headers={"Cache-Control": "private, no-store"})


class ParagraphOut(BaseModel):
    para_no: int
    section: str
    text: str
    question_id: uuid.UUID | None = None


class ParagraphsOut(BaseModel):
    version_id: uuid.UUID
    paragraphs: list[ParagraphOut]


@router.get("/cases/{case_id}/report/paragraphs", response_model=ParagraphsOut)
async def paragraphs(
    case_id: uuid.UUID,
    access: View,
    conn: DbConn,
    crypto: Crypto,
    section: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{0,39}$")] = None,
) -> ParagraphsOut:
    """The latest built report's words as plain text, read-only (screen 16). Nothing is generated here."""
    cur = await conn.execute(
        "select id from app.report_versions where case_id = %s"
        " and exists (select 1 from app.report_paragraphs p where p.report_version_id = report_versions.id)"
        " order by version_no desc limit 1",
        (case_id,),
    )
    found = await cur.fetchone()
    if found is None:
        raise not_found()
    # an appendix stored while the flag was on is stale, unless the report is signed or served: that is what was sealed
    scoped = await _scope_shown(conn, case_id)
    cur = await conn.execute(
        "select para_no, section, text, question_id from app.report_paragraphs where report_version_id = %s"
        " and (%s::text is null or section = %s) and (%s or section <> %s) order by para_no",
        (found[0], section, section, scoped, REVIEW_SCOPE),
    )
    out = [
        ParagraphOut(
            para_no=n,
            section=sec,
            text=(await crypto.decrypt(conn, case_id, bytes(t), purpose=PARAGRAPH_PURPOSE)).decode(),
            question_id=q,
        )
        for n, sec, t, q in await cur.fetchall()
    ]
    return ParagraphsOut(version_id=found[0], paragraphs=out)


@router.get("/cases/{case_id}/report/methodology", response_model=MethodologyOut)
async def methodology_appendix(case_id: uuid.UUID, access: View, conn: DbConn, reads: Reads) -> MethodologyOut:
    found = await methodology(conn, case_id, reads, ai_tasks_used)
    return MethodologyOut(
        pages_read=found.pages_read,
        pages_total=found.pages_total,
        pages_set_aside=found.pages_set_aside,
        incomplete=found.incomplete.codes(),
        tasks=[
            TaskOut(
                task_id=t.task_id,
                model_id=t.model_id,
                region=t.region,
                prompt_version=t.prompt_version,
                calls=t.calls,
                first_at=t.first_at,
                last_at=t.last_at,
            )
            for t in found.tasks
        ],
    )


@router.post("/cases/{case_id}/report/word-import", status_code=501)
async def word_import(case_id: uuid.UUID, access: Build) -> None:
    raise ApiError("not_built_yet", "Bringing changes back from Word is not ready yet.", 501)
