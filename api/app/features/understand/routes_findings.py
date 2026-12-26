"""Screen 13: things to look at (architecture 5.2 "13 Things to look at", slice D brief).

Open findings with the pages they rest on. Only the named expert decides (`finding.decide`); "not
relevant" and "explained elsewhere" need a reason. Nothing closes a finding on its own: a re-run marks
findings no longer found as gone and keeps decisions on the ones still found. A decided finding that is
gone stays listed (`status: gone`, "no longer found") so the expert's decision never vanishes.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import Depends, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, model_validator

from app.core import audit
from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.fact_values import open_rows, value_columns
from app.core.http import DbConn, etag
from app.core.jobs import registry
from app.features.understand import jobs, services  # noqa: F401  (jobs registers rerun_checks)
from app.features.understand.common import case_pack, not_found
from app.features.understand.router import router

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Decide = Annotated[CaseAccess, Depends(require_case_access("finding.decide"))]

Decision = Literal["relevant", "not_relevant", "explained_elsewhere"]
NEEDS_REASON = {"not_relevant", "explained_elsewhere"}


class Evidence(BaseModel):
    fact_id: uuid.UUID
    kind: str
    page_no: int
    event_date: date | None
    summary: str | None
    date_to_check: bool = False  # a suggestion whose date needs checking on the page


class FindingOut(BaseModel):
    id: uuid.UUID
    check_key: str
    rule: str
    gentle: bool
    evidence_fact_ids: list[uuid.UUID]
    evidence_pages: list[int]
    decision: str | None
    reason: str | None
    version: int
    evidence: list[Evidence] = []
    status: Literal["open", "gone"] = "open"
    title: str | None = None
    icon: str | None = None


class CheckRan(BaseModel):
    """One check the latest run used, so the expert can tell a clean list from a check that was held back."""

    key: str
    rule: str | None = None
    title: str | None = None
    used_labels: bool = False
    """The check asked the software to label which entries count as the action (T-13a)."""
    acted_on: int = 0
    """How many entries the software labelled as already acted on (the follow-up this check looks for)."""


class Findings(BaseModel):
    findings: list[FindingOut]
    done: int = 0
    total: int = 0
    checks_run: list[CheckRan] = []
    """The checks the latest run used (none before any run), with the label counts."""


class FindingDecision(BaseModel):
    decision: Decision
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _reason(self) -> FindingDecision:
        if self.decision in NEEDS_REASON and not (self.reason or "").strip():
            raise ValueError("say why")
        return self


class Queued(BaseModel):
    job_id: uuid.UUID


_F = (
    "select f.id, f.check_key, f.rule, f.gentle, f.evidence_fact_ids,"
    " array(select p.bundle_page_no from unnest(f.evidence_page_ids) with ordinality e(id, n)"
    "   join app.pages p on p.id = e.id order by e.n) as evidence_pages,"
    " f.decision, f.reason, f.version, f.status from app.findings f"
)
_SHOWN = "(f.status = 'open' or f.decision is not null)"


async def _with_evidence(conn: DbConn, case_id: uuid.UUID, rows: list[dict[str, Any]], pack: Any) -> list[FindingOut]:
    titles = pack.vocabulary.get("finding_titles")
    titles = titles if isinstance(titles, dict) else {}
    icons = {str(c["key"]): c.get("icon") for c in pack.checks()}
    ids = {i for r in rows for i in r["evidence_fact_ids"]}
    got: dict[uuid.UUID, Evidence] = {}
    if ids:
        async with conn.cursor(row_factory=dict_row) as cur:
            columns = await value_columns(conn)
            await cur.execute(
                f"select f.id as fact_id, f.kind, p.bundle_page_no as page_no, f.event_date, {columns},"  # noqa: S608
                " coalesce(f.status = 'suggested' and f.date_basis = 'please_check', false) as date_to_check"
                " from app.facts f join app.pages p on p.id = f.page_id where f.id = any (%s)",
                (list(ids),),
            )
            found = await cur.fetchall()
            await open_rows(conn, lambda: services.current().words(), case_id, found, id_key="fact_id")
            for r in found:
                text = " ".join((r.pop("value") or "").split())
                got[r["fact_id"]] = Evidence(**r, summary=text[:80] or None)
    return [
        FindingOut(
            **r,
            evidence=[got[i] for i in r["evidence_fact_ids"] if i in got],
            title=titles.get(r["check_key"]),
            icon=icons.get(r["check_key"]),
        )
        for r in rows
    ]


async def _checks_run(conn: DbConn, case_id: uuid.UUID, pack: Any) -> list[CheckRan]:
    """The checks of the case's latest run and how many entries the software counted as the action in each."""
    cur = await conn.execute(
        "select checks, acted_on from app.check_runs where case_id = %s order by created_at desc, id desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return []
    titles = pack.vocabulary.get("finding_titles")
    titles = titles if isinstance(titles, dict) else {}
    rules = {str(c["key"]): c.get("rule") for c in pack.checks()}
    counts = row[1] if isinstance(row[1], dict) else {}
    return [
        CheckRan(
            key=str(key),
            rule=rules.get(str(key)),
            title=titles.get(str(key)),
            used_labels=str(key) in counts,
            acted_on=int(counts.get(str(key), 0)),
        )
        for key in row[0]
    ]


async def _one(request: Request, conn: DbConn, case_id: uuid.UUID, finding_id: uuid.UUID) -> FindingOut:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"{_F} where f.id = %s and f.case_id = %s and {_SHOWN}", (finding_id, case_id))
        row = await cur.fetchone()
    if row is None:
        raise not_found()
    return (await _with_evidence(conn, case_id, [row], await case_pack(request, conn, case_id)))[0]


@router.get("/cases/{case_id}/findings", response_model=Findings)
async def list_findings(case_id: uuid.UUID, access: View, request: Request, conn: DbConn) -> Findings:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            f"{_F} where f.case_id = %s and {_SHOWN}"
            " order by (f.decision is not null), f.status desc, f.created_at, f.id",
            (case_id,),
        )
        rows = await cur.fetchall()
    pack = await case_pack(request, conn, case_id)
    out = await _with_evidence(conn, case_id, rows, pack)
    return Findings(
        findings=out,
        done=sum(1 for f in out if f.decision is not None),
        total=len(out),
        checks_run=await _checks_run(conn, case_id, pack),
    )


@router.post("/cases/{case_id}/findings/rerun", status_code=202, response_model=Queued)
async def rerun(case_id: uuid.UUID, access: Decide, conn: DbConn) -> Queued:
    return Queued(job_id=await registry.enqueue(conn, case_id, "rerun_checks"))


@router.patch("/cases/{case_id}/findings/{finding_id}", response_model=FindingOut)
async def decide(
    case_id: uuid.UUID,
    finding_id: uuid.UUID,
    body: FindingDecision,
    access: Decide,
    request: Request,
    response: Response,
    conn: DbConn,
) -> FindingOut:
    await _one(request, conn, case_id, finding_id)
    reason = body.reason.strip() if body.reason else None
    await conn.execute(
        "update app.findings set decision = %s, reason = %s, version = version + 1 where id = %s",
        (body.decision, reason, finding_id),
    )
    await audit.record(conn, action="finding.decided", target=f"finding:{finding_id}", case_id=case_id)
    out = await _one(request, conn, case_id, finding_id)
    response.headers["etag"] = etag(out.version)
    return out
