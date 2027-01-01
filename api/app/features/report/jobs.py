"""Slice F's worker jobs: `build_report` (screen 16) and `final_check` (screen 17).

`build_report` assembles the case's report (`assemble.py`), lays it out in the named expert's own Word
template (`docx_out.py`, falling back to the standard layout, F16) and as a PDF, and stores a new draft
`report_versions` row with both files sealed under the case key, one `report_paragraphs` row per
paragraph (text sealed), one `citations` row per rendered citation (value and quote sealed) and a
`report_builds` row (citation style, template, fallback, page count, pack versions). Older drafts and
their files are kept. It runs once per job (a retried job does not build twice). No text reaches a log
or a job row (rule 6). `report_builds.printed_sha` is a hash of everything the draft printed.

`final_check` runs the core and pack checks (`checks.py`) on the case's latest draft and T-17 over the
expert's own paragraphs, and stores one `final_check_runs` row: results as keys, outcomes and "Fix it"
targets, warnings as places in the draft (never words), whether it passed and the pack versions.
Asked for by "Check my report" (`build_for_job`), it first builds a new draft, but only when the latest one is not
what the report would print now (ROUGH-016).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core.ai.kit import AiKit
from app.core.contracts import page_states, profile
from app.core.contracts.reports import AFTER_SERVING_TYPES
from app.core.contracts.served import take_report_turn
from app.core.crypto import CaseCrypto, SecretBox
from app.core.jobs import JobContext, registry
from app.core.packs import MergedPack
from app.core.storage import CaseFileStorage, case_prefix
from app.features.report import manifest as manifests
from app.features.report.assemble import (
    PARAGRAPH_PURPOSE,
    QUOTE_PURPOSE,
    VALUE_PURPOSE,
    Assembly,
    assemble,
    template_mapping,
)
from app.features.report.checks import (
    LAYOUT,
    draft_marker,
    draft_out_of_date,
    gather,
    moved_warnings,
    read_by_a_check,
    rules_sha,
    run_checks,
    still_a_draft,
    tone_warnings,
    wording_misstated,
)
from app.features.report.common import is_served, pack_for
from app.features.report.docx_out import render_docx
from app.features.report.pdf_out import render_pdf
from app.features.report.services import current
from app.features.report.words import word

logger = logging.getLogger("app.report")

TEMPLATE_PURPOSE = "report_template"


def file_path(case_id: uuid.UUID, version_id: uuid.UUID, name: str) -> str:
    return f"{case_prefix(case_id)}/report/{version_id}/{name}"


async def _template_file(
    storage: CaseFileStorage, crypto: CaseCrypto, template: profile.ReportTemplate
) -> bytes | None:
    """The template as slice C sealed it (cell box, subject owner:template); None if it cannot be opened."""
    try:
        owner = template.storage_path.split("/")[1]
        sealed = await storage.get(template.storage_path)
        box = SecretBox(crypto.provider)
        opened = box.open(sealed.decode(), purpose=TEMPLATE_PURPOSE, subject=f"{owner}:{template.id}")
        return base64.b64decode(opened)
    except Exception as exc:  # noqa: BLE001 - an unusable template falls back (F16)
        logger.warning("report template unavailable: %s", type(exc).__name__)
        return None


async def _store_rows(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, version_id: uuid.UUID, assembly: Assembly
) -> None:
    """Store the paragraphs together, then the citations that point at them: two round trips however long the report."""
    paragraphs: list[tuple[object, ...]] = []
    citations: list[tuple[object, ...]] = []
    for block in assembly.blocks:
        for para in block.paragraphs:
            paragraph_id, para_no = uuid.uuid4(), len(paragraphs) + 1
            sealed = await crypto.encrypt(conn, case_id, para.text.encode(), purpose=PARAGRAPH_PURPOSE)
            paragraphs.append(
                (
                    paragraph_id,
                    case_id,
                    version_id,
                    para_no,
                    block.key,
                    f"section:{block.key}",
                    sealed,
                    para.question_id,
                )
            )
            for cited in para.cites:
                value = await crypto.encrypt(conn, case_id, (cited.fact.value or "").encode(), purpose=VALUE_PURPOSE)
                quote = await crypto.encrypt(conn, case_id, cited.quote.encode(), purpose=QUOTE_PURPOSE)
                citations.append(
                    (
                        case_id,
                        version_id,
                        paragraph_id,
                        cited.cite_no,
                        cited.fact.id,
                        cited.fact.version,
                        value,
                        quote,
                        cited.fact.page_id,
                    )
                )
    if not paragraphs:
        return
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.report_paragraphs (id, case_id, report_version_id, para_no, section,"
            " content_control_id, text, question_id) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            paragraphs,
        )
        if citations:
            await cur.executemany(
                "insert into app.citations (case_id, report_version_id, paragraph_id, cite_no, fact_id,"
                " fact_version, value_snapshot, quote_verbatim, page_id)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                citations,
            )


def build_clips(assembly: Assembly) -> dict[str, list[dict[str, object]]]:
    """What the draft printed of clips, for signing and the final check: each figure's number, clip, picture hash,
    page, region, place and `para_no` (the number `_store_rows` gives its paragraph, so a figure's line is never sent
    to a model), and each marker that printed `[?]` (section key and number). No caption, no words."""
    figures: list[dict[str, object]] = []
    para_no = 0
    for block in assembly.blocks:
        for para in block.paragraphs:
            para_no += 1
            if para.figure is None:
                continue
            f = para.figure
            figures.append(
                {
                    "n": f.number,
                    "para_no": para_no,
                    "clip_id": str(f.clip_id),
                    "sha256": f.sha256,
                    "page_id": str(f.page_id),
                    "region": f.region,
                    "section": para.section,
                    "question_id": str(para.question_id) if para.question_id else None,
                }
            )
    unresolved: list[dict[str, object]] = [
        {
            "section": u.section,
            "question_id": str(u.question_id) if u.question_id else None,
            "marker": u.marker,
            "reason": u.reason,
        }
        for u in assembly.unresolved
    ]
    return {"figures": figures, "unresolved": unresolved}


def printed_sha(
    assembly: Assembly,
    builder: str,
    template: profile.ReportTemplate | None,
    data: bytes | None,
    headings: dict[str, str],
) -> str:
    """A hash of everything `render_docx`, `render_pdf` and `_store_rows` read, so of what a draft prints and cites.
    Whatever they start to read must be added here: a draft it leaves out would be kept when it should be built again.
    """
    blocks: list[Any] = [
        [
            b.key,
            b.locked,
            headings.get(b.key) or assembly.heading(b.key),
            [
                [
                    p.text,
                    p.question_id,
                    [
                        [c.cite_no, c.page_no, c.quote, c.fact.id, c.fact.version, c.fact.page_id, c.fact.value]
                        for c in p.cites
                    ],
                    # the picture's bytes were just compared with this sha256
                    [p.figure.number, p.figure.clip_id, p.figure.sha256, p.figure.page_id, p.figure.region]
                    if p.figure is not None
                    else None,
                ]
                for p in b.paragraphs
            ],
        ]
        for b in assembly.blocks
    ]
    parts = [
        builder,
        LAYOUT,
        assembly.style,
        assembly.language,
        assembly.title,
        blocks,
        build_clips(assembly)["unresolved"],
        assembly.front_matter_sha,
        assembly.writing_sha,
        [template.id, template.heading_map, template.mapping] if template is not None else None,
        hashlib.sha256(data).hexdigest() if data is not None else None,  # None: it could not be opened (F16)
    ]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


async def _unchanged_draft(
    conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto, printed: str
) -> uuid.UUID | None:
    """The newest version of this slice's report, if it is a draft that printed exactly `printed` and that signing
    would not call out of date. Anything else (none, signed, older than the record of what it printed) is None."""
    cur = await conn.execute(
        "select v.id, v.status, b.printed_sha from app.report_versions v"
        " left join app.report_builds b on b.report_version_id = v.id"
        " where v.case_id = %s and v.type <> all(%s) order by v.version_no desc limit 1",
        (case_id, list(AFTER_SERVING_TYPES)),
    )
    row = await cur.fetchone()
    if row is None or row[1] != "draft" or row[2] != printed:
        return None
    version_id: uuid.UUID = row[0]
    return version_id if await draft_out_of_date(conn, case_id, pack, crypto, version_id) is None else None


async def _checks_wording(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    kit: AiKit | None,
    texts: Sequence[str],
) -> bool:
    """Whether the report may say the wording check reads these paragraphs: a check already has, whatever later runs
    could not do; else the cell has a model and the last final check of this case did not fail to run it."""
    if await read_by_a_check(conn, case_id, pack, crypto, texts):
        return True
    if kit is None:
        return False
    cur = await conn.execute(
        "select warnings_status from app.final_check_runs where case_id = %s order by at desc limit 1", (case_id,)
    )
    row = await cur.fetchone()
    return row is None or row[0] != "not_run"


async def build(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    job_id: uuid.UUID | None,
    *,
    only_if_changed: bool = False,
    checks_wording: bool | None = None,
) -> uuid.UUID:
    """Build a new draft of the case's report on the job's connection; returns its version id. `only_if_changed`
    returns the latest draft instead when the report would print the same again; decided inside the report turn, so
    a build that has just finished is seen. `checks_wording`: what the wording check did, if known."""
    services = current()
    crypto, storage = services.case_crypto(), services.files()
    await take_report_turn(conn, case_id)
    pack = await pack_for(conn, services.packs, case_id)
    cur = await conn.execute("select citation_style from app.report_settings where case_id = %s", (case_id,))
    row = await cur.fetchone()
    style = str(row[0]) if row else "page"
    template = await profile.report_template(conn, case_id)
    data = await _template_file(storage, crypto, template) if template is not None else None

    async def wording(texts: Sequence[str]) -> bool:
        if checks_wording is not None:
            return checks_wording
        return await _checks_wording(conn, case_id, pack, crypto, services.kit, texts)

    assembly = await assemble(
        conn, case_id, pack, services.reads, crypto, template, style, storage, checks_wording=wording
    )
    docx_bytes, fallback = render_docx(assembly, data, template)
    headings: dict[str, str] = {}
    if template is not None and not fallback:
        texts = {int(h["index"]): str(h.get("text", "")) for h in template.heading_map if isinstance(h, dict)}
        mapped = template_mapping([b.key for b in assembly.blocks], template)
        headings = {k: texts[i] for k, i in mapped.items() if i in texts}
    builder = draft_marker(pack)
    printed = printed_sha(assembly, builder, template, data, headings)
    if only_if_changed:
        same = await _unchanged_draft(conn, case_id, pack, crypto, printed)
        if same is not None:
            return same
    pdf_bytes, pages = render_pdf(assembly, headings)

    cur = await conn.execute(
        "select coalesce(max(version_no), 0) + 1 from app.report_versions where case_id = %s", (case_id,)
    )
    numbered = await cur.fetchone()
    assert numbered is not None
    version_no = int(numbered[0])
    version_id = uuid.uuid4()
    docx_path = file_path(case_id, version_id, "report.docx")
    pdf_path = file_path(case_id, version_id, "report.pdf")
    await storage.put(docx_path, await crypto.encrypt(conn, case_id, docx_bytes, purpose=docx_path))
    await storage.put(pdf_path, await crypto.encrypt(conn, case_id, pdf_bytes, purpose=pdf_path))
    await conn.execute(
        "insert into app.report_versions (id, case_id, version_no, type, display_name, docx_path, pdf_path)"
        " values (%s, %s, %s, 'main', %s, %s, %s)",
        (version_id, case_id, version_no, word(pack.language, "draft", n=version_no), docx_path, pdf_path),
    )
    await _store_rows(conn, crypto, case_id, version_id, assembly)
    await conn.execute(
        "insert into app.report_builds (report_version_id, case_id, job_id, citation_style, template_id,"
        " template_fallback, page_count, pack_versions, clips, front_matter_sha,"
        " writing_sha, builder_version, printed_sha)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            version_id,
            case_id,
            job_id,
            style,
            template.id if template is not None else None,
            fallback,
            pages,
            Jsonb(pack.versions),
            Jsonb(build_clips(assembly)),
            assembly.front_matter_sha,
            assembly.writing_sha,
            builder,
            printed,
        ),
    )
    return version_id


@registry.kind("build_report", interactive=True, changes_case=False)
async def build_report(ctx: JobContext) -> None:
    async def work(conn: AsyncConnection) -> None:
        await build(conn, ctx.case_id, ctx.job_id)

    await ctx.step("build", work)


async def latest_draft(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID | None:
    """The newest draft of this slice's report; slice G's own versions (answers, supplementary) are skipped. None once
    the report is served: a draft left over from before can be neither checked nor signed (rule 8)."""
    if await is_served(conn, case_id):
        return None
    cur = await conn.execute(
        "select id from app.report_versions where case_id = %s and status = 'draft' and type <> all(%s)"
        " order by version_no desc limit 1",
        (case_id, list(AFTER_SERVING_TYPES)),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def check(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID | None) -> uuid.UUID | None:
    """Run the final check on the latest draft on the job's connection; returns the run's id."""
    services = current()
    version_id = await latest_draft(conn, case_id)
    if version_id is None:
        return None
    pack = await pack_for(conn, services.packs, case_id)
    progressive = await manifests.progressive(conn, case_id)
    # Read before anything is gathered: a change during the run then leaves the result out of date.
    revision = (await page_states.current_revision(conn, case_id)).number if progressive else None
    inputs = await gather(conn, case_id, pack, services.case_crypto(), services.reads, version_id, services.files())
    results = await run_checks(inputs)
    warnings, status = await tone_warnings(inputs, services.kit)
    if not await still_a_draft(conn, version_id):  # sealed while we checked: its last run stands, nothing is built
        return None
    ran = await wording_misstated(inputs, status)
    # A draft that says otherwise than what this run did is built again to say what happened, and that one is checked,
    # so a run that passes can be signed and the wording check blocks nothing. An older draft is failing already.
    if ran is not None and await draft_out_of_date(conn, case_id, pack, services.case_crypto(), version_id) is None:
        version_id = await build(conn, case_id, job_id, checks_wording=ran)
        read = inputs
        inputs = await gather(conn, case_id, pack, services.case_crypto(), services.reads, version_id, services.files())
        results = await run_checks(inputs)
        warnings = moved_warnings(warnings, read, inputs)
    digest = None
    if progressive:  # what signing will compare with (ADR 0050)
        manifest = await manifests.build_manifest(
            conn,
            case_id,
            version_id=version_id,
            pack=pack,
            reads=services.reads,
            crypto=services.case_crypto(),
        )
        digest = manifest.hash
    cur = await conn.execute(
        "insert into app.final_check_runs (case_id, report_version_id, results, warnings, warnings_status, passed,"
        " pack_versions, rules_sha, job_id, processing_revision, manifest_hash)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (
            case_id,
            version_id,
            Jsonb([r.out() for r in results]),
            Jsonb(warnings),
            status,
            all(r.outcome != "failed" for r in results),
            Jsonb(pack.versions),
            rules_sha(pack),
            job_id,
            revision,
            digest,
        ),
    )
    row = await cur.fetchone()
    return row[0] if row else None


@registry.kind("final_check", interactive=True, changes_case=False)
async def final_check(ctx: JobContext) -> None:
    async def build_first(conn: AsyncConnection) -> None:
        cur = await conn.execute(
            "select 1 from app.report_settings where case_id = %s and build_for_job = %s", (ctx.case_id, ctx.job_id)
        )
        # Whatever the draft prints may have changed since it was built, so "Check my report" compares all of it.
        if await cur.fetchone() is not None:
            await build(conn, ctx.case_id, ctx.job_id, only_if_changed=True)

    async def work(conn: AsyncConnection) -> None:
        await check(conn, ctx.case_id, ctx.job_id)

    await ctx.step("build", build_first)
    await ctx.step("check", work)
