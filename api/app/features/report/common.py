"""Small helpers shared by the slice F routes: access, the case's packs, encryption and storage."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import Depends, Request
from pydantic import BaseModel

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.reading import PageReadLog
from app.core.contracts.reports import AFTER_SERVING_TYPES
from app.core.crypto import CaseCrypto
from app.core.errors import ApiError
from app.core.http import DbConn
from app.core.packs import MergedPack, PackLibrary
from app.core.storage import CaseFileStorage

View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Build = Annotated[CaseAccess, Depends(require_case_access("report.build"))]
Write = Annotated[CaseAccess, Depends(require_case_access("opinion.write"))]
Sign = Annotated[CaseAccess, Depends(require_case_access("report.sign"))]
Serve = Annotated[CaseAccess, Depends(require_case_access("report.serve"))]
Withdraw = Annotated[CaseAccess, Depends(require_case_access("report.withdraw"))]


def not_found() -> ApiError:
    return ApiError("not_found", "Not found.", 404)


def invalid(*fields: str) -> ApiError:
    return ApiError("invalid", "Check the highlighted fields.", 422, fields=list(fields))


async def is_served(conn: Any, case_id: uuid.UUID) -> bool:
    """Rule 8: the main report is locked for good once served (or withdrawn after serving)."""
    cur = await conn.execute(
        "select 1 from app.report_versions where case_id = %s and status in ('served', 'withdrawn')"
        " and type <> all(%s) limit 1",
        (case_id, list(AFTER_SERVING_TYPES)),
    )
    return await cur.fetchone() is not None


async def hold_versions(conn: Any, case_id: uuid.UUID) -> None:
    """Lock all the case's versions, drafts too, until the request ends, so signing and serving take turns; in id
    order, so that no two of them can deadlock. Read what they are now in a later statement: this one sees them as
    they were before it waited."""
    await conn.execute("select 1 from app.report_versions where case_id = %s order by id for update", (case_id,))


async def refuse_if_served(conn: Any, case_id: uuid.UUID) -> None:
    """A new build, final check or sign is refused once served; corrections go through the supplementary
    report (screen 21b)."""
    if await is_served(conn, case_id):
        raise served_already()


def served_already() -> ApiError:
    return ApiError(
        "served_use_supplementary", "This report has been served. Use the supplementary report to correct it.", 409
    )


class Queued(BaseModel):
    job_id: uuid.UUID


def _crypto(request: Request) -> CaseCrypto:
    crypto: CaseCrypto | None = request.app.state.crypto
    if crypto is None:
        raise ApiError("unavailable", "Saving is not ready.", 503)
    return crypto


def _storage(request: Request) -> CaseFileStorage:
    storage: CaseFileStorage | None = request.app.state.storage
    if storage is None:
        raise ApiError("unavailable", "Files are not ready.", 503)
    return storage


def _reads(request: Request) -> PageReadLog | None:
    reads: PageReadLog | None = getattr(request.app.state, "page_reads", None)
    return reads


Crypto = Annotated[CaseCrypto, Depends(_crypto)]
Storage = Annotated[CaseFileStorage, Depends(_storage)]
Reads = Annotated[PageReadLog | None, Depends(_reads)]


async def pack_for(conn: Any, library: PackLibrary, case_id: uuid.UUID) -> MergedPack:
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    return library.combine(str(row[0]), str(row[1]), str(row[2]))


async def case_pack(request: Request, conn: DbConn, case_id: uuid.UUID) -> MergedPack:
    return await pack_for(conn, request.app.state.packs, case_id)


Pack = Annotated[MergedPack, Depends(case_pack)]
