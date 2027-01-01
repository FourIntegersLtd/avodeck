"""The reads only these routes need, and the walk the worker takes a page along; states and regions themselves come
from `core/contracts/page_states.py`."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from psycopg import AsyncConnection

from app.core.contracts import page_states
from app.core.contracts.page_states import FailureReason, PageMove, PageStateName

# the allowed moves (state-machines.md "Page") that lead from each state to each target
_PATHS: dict[str, dict[str, tuple[PageStateName, ...]]] = {
    "words_available": {
        "cut": ("words_available",),
        "extracted": ("words_available",),
        "checked": ("words_available",),
        "failed": ("words_available",),
    },
    "checked": {
        "cut": ("words_available", "extracted", "checked"),
        "words_available": ("extracted", "checked"),
        "extracted": ("checked",),
        "failed": ("words_available", "extracted", "checked"),
    },
    "failed": {
        "cut": ("failed",),
        "words_available": ("failed",),
        "extracted": ("failed",),
        "checked": ("words_available", "failed"),
    },
}


async def page_id(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> uuid.UUID | None:
    cur = await conn.execute(
        "select id from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s",
        (case_id, page_no),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def walk(conn: AsyncConnection, targets: Mapping[uuid.UUID, tuple[PageStateName, FailureReason | None]]) -> None:
    """Take each page to its target state by allowed moves; a page already there is left alone. Worker only."""
    if not targets:
        return
    await page_states.lock_bundle_revisions(conn)
    cur = await conn.execute("select id, state from app.pages where id = any(%s)", (list(targets),))
    paths = {page_id: _PATHS[targets[page_id][0]].get(state, ()) for page_id, state in await cur.fetchall()}
    for step in range(max(map(len, paths.values()), default=0)):
        await page_states.advance_pages(
            conn,
            [
                PageMove(page_id, path[step], targets[page_id][1] if path[step] == "failed" else None)
                for page_id, path in paths.items()
                if len(path) > step
            ],
        )
