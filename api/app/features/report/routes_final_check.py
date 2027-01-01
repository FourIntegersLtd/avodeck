"""Screen 17: the final check before signing, and acknowledging corrected declaration wording (F34).

`POST .../report/final-check` queues `final_check` on the latest draft (202; 409 `not_built` without a
draft); while one is already queued for the case it returns that job instead of queueing another.
`GET .../report/final-check/latest` gives the newest run: each check's outcome with its "Fix it"
targets, T-17's warnings with the flagged words read back from the sealed draft, whether the run is for the
newest version (`current`) and whether the pack's declaration wording changed since the expert last
acknowledged it. `POST .../report/declarations/acknowledge` records that the named expert has read the
current wording; only they may (`opinion.write`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from psycopg import AsyncConnection
from pydantic import BaseModel, model_serializer

from app.core.contracts.focus import SPOT_CHECK_SAMPLE_SIZE
from app.core.contracts.reports import AFTER_SERVING_TYPES
from app.core.errors import ApiError
from app.core.http import DbConn
from app.core.jobs import registry
from app.features.report import manifest as manifests
from app.features.report.assemble import PARAGRAPH_PURPOSE, opened_page_ids, sign_off_screening
from app.features.report.checks import (
    CLIPS,
    CORE_CHECKS,
    checks_moved_on,
    declaration_version,
    draft_out_of_date,
    findings_moved_on,
    reading_moved_on,
    statement_moved_on,
    wording_help_unsaid,
)
from app.features.report.common import Build, Crypto, Pack, Queued, Reads, View, Write, not_found, refuse_if_served
from app.features.report.jobs import latest_draft
from app.features.report.read_once import ReadOnce
from app.features.report.router import router


class Fix(BaseModel):
    screen: str
    item: str
    sentence: int | None = None  # the sentence to open on screen 15

    @model_serializer(mode="wrap")
    def _without_no_sentence(self, handler):  # type: ignore[no-untyped-def]
        data = handler(self)
        if data.get("sentence") is None:
            data.pop("sentence", None)
        return data


class CheckResult(BaseModel):
    key: str
    source: str
    outcome: str
    count: int
    fix: Fix | None = None
    fixes: list[Fix]
    text: str | None = None
    code: str | None = None
    explain: str | None = None
    checked: int | None = None
    total: int | None = None
    unit: str | None = None


class Warning(BaseModel):
    paragraph_id: uuid.UUID
    para_no: int
    section: str
    question_id: uuid.UUID | None = None
    type: str
    words: str


class SigningState(BaseModel):
    """The page manifest's view of the case (ADR 0050): `open` is what still stops a signature."""

    revision: int
    open: list[manifests.SigningItem]


class ScreeningFacts(BaseModel):
    """The AI screening, as the sign-off screen states it: the pages it marked `may` that are not opened, by number,
    and, only when over the pack's limit, how many of the screened entries it marked `clear`."""

    may_pages: list[int]
    share_clear: int | None = None
    share_screened: int | None = None

    @model_serializer(mode="wrap")
    def _without_no_share(self, handler):  # type: ignore[no-untyped-def]
        data = handler(self)
        if data.get("share_clear") is None:
            data.pop("share_clear", None)
            data.pop("share_screened", None)
        return data


class FinalCheckOut(BaseModel):
    id: uuid.UUID
    report_version_id: uuid.UUID
    at: datetime
    passed: bool
    current: bool
    results: list[CheckResult]
    warnings: list[Warning]
    warnings_status: str
    pack_versions: dict[str, str]
    declaration_changed: bool
    failed: list[CheckResult] = []
    not_run: list[CheckResult] = []
    passed_checks: list[CheckResult] = []
    failed_count: int = 0
    warned: list[CheckResult] = []
    warned_count: int = 0
    ready: bool = False
    new_draft_no: int | None = None  # a draft made by a check and not yet reported when this one was asked for
    # How many entries `spot_check_done` asks the expert to look at; the screen says this number.
    spot_check_sample_size: int = SPOT_CHECK_SAMPLE_SIZE
    # None while `PIPELINE_PROGRESSIVE_READY` is off, for a case not processed progressively and for a signed version.
    processing: SigningState | None = None
    screening: ScreeningFacts | None = None  # left out while there is no screening to speak of

    @model_serializer(mode="wrap")
    def _without_no_screening(self, handler):  # type: ignore[no-untyped-def]
        data = handler(self)
        if data.get("screening") is None:
            data.pop("screening", None)
        return data


class Acknowledged(BaseModel):
    acknowledged: str


@router.post("/cases/{case_id}/report/final-check", status_code=202, response_model=Queued)
async def run_final_check(case_id: uuid.UUID, access: Build, conn: DbConn, build: bool = False) -> Queued:
    """`?build=true` ("Check my report"): the same job first builds a new draft if the report would now print
    something else, then checks it (ROUGH-016)."""
    if build:
        await refuse_if_served(conn, case_id)
    elif await latest_draft(conn, case_id) is None:
        raise ApiError("not_built", "Build the report first.", 409)
    # One waiting check of each sort per case: every click while one is queued gets that job back, so a loop of
    # requests cannot queue a model call each. A build only reuses the job already marked to build: marking
    # another here would not be committed before a worker could start it.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"final_check:{case_id}",))
    cur = await conn.execute(
        "select id from app.jobs where case_id = %(case)s and kind = 'final_check' and status = 'queued'"
        " and (not %(build)s or id = (select build_for_job from app.report_settings where case_id = %(case)s))"
        " order by created_at limit 1",
        {"case": case_id, "build": build},
    )
    waiting = await cur.fetchone()
    job_id = waiting[0] if waiting is not None else await registry.enqueue(conn, case_id, "final_check")
    if build:
        await conn.execute(
            "insert into app.report_settings (case_id, build_for_job) values (%s, %s)"
            " on conflict (case_id) do update set build_for_job = excluded.build_for_job",
            (case_id, job_id),
        )
    return Queued(job_id=job_id)


# The number of the draft a run is of, if a final check made it and no other check of it had finished when this one was
# asked for: a reload during the check, or a check that failed after its build, must not lose the news (ROUGH-016).
_NEW_DRAFT = (
    " (select v.version_no from app.report_builds b join app.report_versions v on v.id = b.report_version_id"
    " join app.jobs built on built.id = b.job_id and built.kind = 'final_check'"
    " join app.jobs asked on asked.id = r.job_id"
    " where v.id = r.report_version_id and not exists (select 1 from app.final_check_runs earlier"
    " join app.jobs told on told.id = earlier.job_id where earlier.report_version_id = r.report_version_id"
    " and earlier.job_id <> r.job_id and told.finished_at <= asked.created_at))"
)


async def _acknowledged(conn: Any, case_id: uuid.UUID) -> str | None:
    cur = await conn.execute(
        "select acknowledged_declaration_version from app.report_settings where case_id = %s", (case_id,)
    )
    row = await cur.fetchone()
    return row[0] if row else None


@router.get("/cases/{case_id}/report/final-check/latest", response_model=FinalCheckOut)
async def latest_final_check(
    case_id: uuid.UUID, access: View, conn: DbConn, crypto: Crypto, pack: Pack, reads: Reads = None
) -> FinalCheckOut:
    conn = cast(AsyncConnection, ReadOnce(conn))  # several of the comparisons below need the same lists
    cur = await conn.execute(
        "select id, report_version_id, at, passed, results, warnings, warnings_status, pack_versions, rules_sha,"
        + _NEW_DRAFT
        + ", processing_revision, manifest_hash from app.final_check_runs r"
        " where case_id = %s order by at desc, created_at desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    run_id, version_id, at, passed, results, warnings, status, versions, rules, made, revision, digest = row
    cur = await conn.execute(
        "select id, status from app.report_versions where case_id = %s and type <> all(%s)"
        " order by version_no desc limit 1",
        (case_id, list(AFTER_SERVING_TYPES)),
    )
    newest = await cur.fetchone()
    shown: list[Warning] = []
    flagged = list({uuid.UUID(w["paragraph_id"]) for w in warnings})
    cur = await conn.execute("select id, text from app.report_paragraphs where id = any(%s)", (flagged,))
    texts: dict[uuid.UUID, str] = {
        pid: (await crypto.decrypt(conn, case_id, bytes(sealed), purpose=PARAGRAPH_PURPOSE)).decode()
        for pid, sealed in await cur.fetchall()
    }
    for w in warnings:
        words = texts.get(uuid.UUID(w["paragraph_id"]), "")[int(w["start"]) : int(w["end"])]
        if words:
            shown.append(Warning(**{k: v for k, v in w.items() if k not in ("start", "end")}, words=words))
    acknowledged = await _acknowledged(conn, case_id)
    # A draft's run stored before a check was removed still holds its row, for which the screen has no words; it is out
    # of date (`reading_moved_on`), so the expert runs it again. A signed version keeps what it was signed with.
    gone: set[str] = set()
    if newest is not None and newest[1] == "draft":
        gone = {r["key"] for r in results if r["source"] == "core"} - {*CORE_CHECKS, *CLIPS}
    checks = [CheckResult.model_validate(r) for r in results if r["key"] not in gone]
    current = newest is not None and newest[0] == version_id
    # a signed version keeps what it was signed with; only a draft can fall behind the case
    if current and newest is not None and newest[1] == "draft":
        # the added declaration wording is readable only with `report.build`: without it the details cannot be
        # compared (and such a person cannot sign)
        details = "report.build" in access.allowed_actions
        current = await draft_out_of_date(conn, case_id, pack, crypto, version_id, details=details) is None
        current = current and not checks_moved_on(pack, results, rules)
        current = current and not await findings_moved_on(conn, case_id, results)
        current = current and not await wording_help_unsaid(conn, case_id, pack.language, crypto, version_id)
        if current:
            # with no read log to ask, only which checks apply can be compared; signing still re-runs them all
            own = access.case_role == "named_expert" and reads is not None
            current = not await reading_moved_on(conn, case_id, pack, crypto, reads, version_id, results, own_reads=own)
    processing = None
    if newest is not None and newest[1] == "draft" and await manifests.progressive(conn, case_id):
        manifest = await manifests.build_manifest(
            conn,
            case_id,
            version_id=newest[0],
            pack=pack,
            reads=reads,
            crypto=crypto,
            opened_pages=opened_page_ids,
        )
        processing = SigningState(revision=manifest.revision, open=manifests.signable(manifest))
        # both comparisons are of what only the named expert can see: pages opened among it
        if current and access.case_role == "named_expert":
            current = (revision, digest) == (manifest.revision, manifest.hash)
            current = current and not await statement_moved_on(conn, case_id, pack, crypto, reads, version_id, manifest)
    said = None
    if access.case_role == "named_expert":  # nobody else can see which pages the expert opened
        said = await sign_off_screening(conn, case_id, reads, pack, opened_page_ids)
    screening = None
    if said is not None:
        clear, screened = said.share or (None, None)
        screening = ScreeningFacts(may_pages=said.may_pages, share_clear=clear, share_screened=screened)
    return FinalCheckOut(
        processing=processing,
        screening=screening,
        id=run_id,
        report_version_id=version_id,
        new_draft_no=made,
        at=at,
        passed=passed,
        current=current,
        results=checks,
        failed=[c for c in checks if c.outcome == "failed"],
        not_run=[c for c in checks if c.outcome == "not_run"],
        passed_checks=[c for c in checks if c.outcome == "passed"],
        failed_count=sum(1 for c in checks if c.outcome == "failed"),
        warned=[c for c in checks if c.outcome == "warning"],
        warned_count=sum(1 for c in checks if c.outcome == "warning"),
        ready=bool(passed) and current and not (processing and processing.open),
        warnings=shown,
        warnings_status=status,
        pack_versions=versions,
        declaration_changed=acknowledged is not None and acknowledged != declaration_version(pack),
    )


@router.post("/cases/{case_id}/report/declarations/acknowledge", response_model=Acknowledged)
async def acknowledge_declarations(case_id: uuid.UUID, access: Write, conn: DbConn, pack: Pack) -> Acknowledged:
    version = declaration_version(pack)
    await conn.execute(
        "insert into app.report_settings (case_id, acknowledged_declaration_version, version) values (%s, %s, 2)"
        " on conflict (case_id) do update set"
        " acknowledged_declaration_version = excluded.acknowledged_declaration_version,"
        " version = app.report_settings.version + 1, updated_at = now()",
        (case_id, version),
    )
    return Acknowledged(acknowledged=version)
