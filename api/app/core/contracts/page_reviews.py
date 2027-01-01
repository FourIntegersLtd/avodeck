"""What the expert has done, and has still to do, about each page's states (ADR 0050): slice B's events, read by
the report's manifest and final check (slice F).

An acknowledgement is current only while the page's result hash still matches. The hash covers the page's facts by id
and `result_version`, which rises when the system (never the expert's own check) changes a fact or what is open on it.
Ids, codes and the sealed limitation only: nothing here is page text (rule 6). Runs on the caller's connection, so
row-level security applies.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict, Field

Disposition = Literal["fact_extracted", "no_fact", "illegible", "duplicate_or_struck", "unresolved_disclosed"]
Outcome = Literal["legible", "partly_legible", "illegible", "no_relevant_information"]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class RegionDisposition(_Record):
    region_id: uuid.UUID
    disposition: Disposition
    person_id: uuid.UUID
    at: datetime


class OwnEyesCheck(_Record):
    id: uuid.UUID
    person_id: uuid.UUID
    by_named_expert: bool  # only the named expert's check can satisfy signability where the page is relied on
    at: datetime
    scope: Literal["page", "region"]
    region_id: uuid.UUID | None
    outcome: Outcome
    fact_ids: list[uuid.UUID]
    region_ids: list[uuid.UUID]
    image_sha256: str
    limitation_sealed: bytes | None  # sealed with the case key under `limitation_purpose(id)`


class PageReview(_Record):
    page_id: uuid.UUID
    page_no: int
    result_hash: str
    late_facts: list[uuid.UUID] = Field(default_factory=list)  # waiting for an acknowledgement
    # None: nothing on the page was ever acknowledged. False: the page's facts changed since, so the note is back.
    acknowledgement_current: bool | None = None
    acknowledged_facts: list[uuid.UUID] = Field(default_factory=list)  # every fact any acknowledgement named
    conflicts: list[uuid.UUID] = Field(default_factory=list)
    possible_duplicates: list[uuid.UUID] = Field(default_factory=list)
    incomplete: list[uuid.UUID] = Field(default_factory=list)
    region_dispositions: list[RegionDisposition] = Field(default_factory=list)  # the latest for each region
    own_eyes: list[OwnEyesCheck] = Field(default_factory=list)


def limitation_purpose(check_id: uuid.UUID) -> str:
    return f"own_eyes_checks/{check_id}/limitation"


def _hash(facts: Iterable[tuple[uuid.UUID, int]]) -> str:
    lines = "\n".join(f"{i}:{v}" for i, v in sorted((str(i), v) for i, v in facts))
    return hashlib.sha256(lines.encode()).hexdigest()


async def page_results(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """The page's result set: each fact the system has not withdrawn, with its `result_version`."""
    cur = await conn.execute(
        "select id, result_version from app.facts where case_id = %s and page_id = %s and withdrawn_reason is null"
        " order by id",
        (case_id, page_id),
    )
    return [(i, int(v)) for i, v in await cur.fetchall()]


async def page_result_hash(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> str:
    return _hash(await page_results(conn, case_id, page_id))


async def page_reviews(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID | None = None) -> list[PageReview]:
    """One entry for each page with an event or an open item, in page order; `page_id` narrows it to one page."""
    args: dict[str, Any] = {"case": case_id, "page": page_id}
    one = " and (%(page)s::uuid is null or page_id = %(page)s)"
    pages: dict[uuid.UUID, dict[str, Any]] = {}

    def of(page: uuid.UUID) -> dict[str, Any]:
        return pages.setdefault(page, {})

    cur = await conn.execute(
        "select page_id, id, needs_resolution from app.facts where case_id = %(case)s"  # noqa: S608 (fixed)
        " and withdrawn_reason is null and status <> 'rejected' and cardinality(needs_resolution) > 0"
        + one
        + " order by created_at, id",
        args,
    )
    keys = {"late": "late_facts", "conflict": "conflicts", "incomplete": "incomplete"}
    keys["possible_duplicate"] = "possible_duplicates"
    for page, fact_id, needs in await cur.fetchall():
        for item in needs:
            of(page).setdefault(keys[item], []).append(fact_id)

    acks: dict[uuid.UUID, list[tuple[list[uuid.UUID], str]]] = {}
    cur = await conn.execute(
        "select page_id, fact_ids, result_hash from app.late_fact_acknowledgements where case_id = %(case)s"  # noqa: S608
        + one,
        args,
    )
    for page, fact_ids, digest in await cur.fetchall():
        of(page)
        acks.setdefault(page, []).append((fact_ids, digest))

    cur = await conn.execute(
        "select distinct on (region_id) page_id, region_id, disposition, person_id, at"  # noqa: S608
        " from app.region_dispositions where case_id = %(case)s" + one + " order by region_id, at desc, id",
        args,
    )
    for page, region_id, disposition, person_id, at in await cur.fetchall():
        of(page).setdefault("region_dispositions", []).append(
            RegionDisposition(region_id=region_id, disposition=disposition, person_id=person_id, at=at)
        )

    cur = await conn.execute(
        "select o.page_id, o.id, o.person_id, o.person_id = c.named_expert_id, o.at, o.region_id, o.outcome,"  # noqa: S608
        " o.fact_ids, o.region_ids, o.image_sha256, o.limitation_sealed"
        " from app.own_eyes_checks o join app.cases c on c.id = o.case_id where o.case_id = %(case)s"
        + one.replace("page_id =", "o.page_id =")
        + " order by o.at, o.id",
        args,
    )
    for (
        page,
        check_id,
        person_id,
        named,
        at,
        region_id,
        outcome,
        fact_ids,
        region_ids,
        sha,
        sealed,
    ) in await cur.fetchall():
        of(page).setdefault("own_eyes", []).append(
            OwnEyesCheck(
                id=check_id,
                person_id=person_id,
                by_named_expert=bool(named),
                at=at,
                scope="page" if region_id is None else "region",
                region_id=region_id,
                outcome=outcome,
                fact_ids=fact_ids,
                region_ids=region_ids,
                image_sha256=sha,
                limitation_sealed=None if sealed is None else bytes(sealed),
            )
        )
    if not pages:
        return []

    cur = await conn.execute(
        "select id, bundle_page_no from app.pages where id = any(%s) order by bundle_page_no", (list(pages),)
    )
    numbered = await cur.fetchall()
    cur = await conn.execute(
        "select page_id, id, result_version from app.facts where case_id = %s and page_id = any(%s)"
        " and withdrawn_reason is null",
        (case_id, list(pages)),
    )
    results: dict[uuid.UUID, list[tuple[uuid.UUID, int]]] = {}
    for page, fact_id, version in await cur.fetchall():
        results.setdefault(page, []).append((fact_id, int(version)))

    out = []
    for page, number in numbered:
        digest = _hash(results.get(page, []))
        mine = acks.get(page, [])
        out.append(
            PageReview(
                page_id=page,
                page_no=number,
                result_hash=digest,
                acknowledgement_current=any(h == digest for _, h in mine) if mine else None,
                acknowledged_facts=sorted({i for ids, _ in mine for i in ids}),
                **pages[page],
            )
        )
    return out
