"""Counts the case's step bar takes from the slice that owns them, so there is one source for each.

`GET /v1/cases/{case_id}/steps/progress` counts from shared tables itself (`core/step_progress.py`) except where
"done" is a slice's own rule: then the app factory registers that slice's count here.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from psycopg import AsyncConnection

from app.core.contracts.pipeline import EntryPoint
from app.core.crypto import CaseCrypto
from app.core.packs import MergedPack


class AnsweredCount(Protocol):
    async def __call__(
        self, conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
    ) -> tuple[int, int]:
        """(questions answered, questions to answer), by the writing slice's rule, on the caller's connection."""
        ...


# Read by the step bar and by the case's current step; slice E fills it (`features/write/routes_progress.py`).
answered_count: EntryPoint[AnsweredCount] = EntryPoint("answered_count")
