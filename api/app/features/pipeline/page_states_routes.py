"""`GET /v1/cases/{id}/page-states` and `GET /v1/cases/{id}/pages/{n}/regions` (architecture 5.2, ADR 0050).

Page states are counts and states: the failure reason is not sent. A region is a hint about what its page
holds, so it is behind the same blind-read gate as the page's facts (rule 3).
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Annotated

from fastapi import Depends

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts import page_states as contract
from app.core.contracts.reading import require_page_read
from app.core.errors import ApiError
from app.core.http import DbConn, router
from app.features.pipeline import page_states_repo as repo
from app.features.pipeline.page_states_schemas import (
    PageStateCounts,
    PageStateItem,
    PageStates,
    UnresolvedRegion,
    UnresolvedRegions,
)

page_states_router = router()


@page_states_router.get("/{case_id}/page-states", response_model=PageStates)
async def page_states(
    case_id: uuid.UUID,
    conn: DbConn,
    _: Annotated[CaseAccess, Depends(require_case_access("case.view_content"))],
) -> PageStates:
    # The revision first: if a page moves in between, the number is the older one and a check against it refuses.
    revision = await contract.current_revision(conn, case_id)
    pages = await contract.page_states(conn, case_id)
    return PageStates(
        revision=revision.number,
        counts=PageStateCounts.model_validate(Counter(p.state for p in pages)),
        pages=[PageStateItem(page_no=p.page_no, state=p.state) for p in pages],
    )


@page_states_router.get("/{case_id}/pages/{page_no}/regions", response_model=UnresolvedRegions)
async def page_regions(
    case_id: uuid.UUID,
    page_no: str,
    conn: DbConn,
    _: Annotated[CaseAccess, Depends(require_page_read())],
) -> UnresolvedRegions:
    page = await repo.page_id(conn, case_id, int(page_no))
    if page is None:
        raise ApiError("not_found", "We couldn't find that page.", 404)
    found = await contract.page_regions(conn, page)
    return UnresolvedRegions(regions=[UnresolvedRegion(id=r.id, word_ids=r.word_ids, reason=r.reason) for r in found])
