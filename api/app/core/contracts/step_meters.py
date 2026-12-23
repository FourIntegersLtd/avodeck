"""Counts the case's step bar takes from the slice that owns them, so there is one source for each.

`GET /v1/cases/{case_id}/steps/progress` counts from shared tables itself (`core/step_progress.py`) except where
"done" is a slice's own rule: then the app factory registers that slice's count here.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from fastapi import Request
from psycopg import AsyncConnection

from app.core.auth.access import CaseAccess
from app.core.contracts.pipeline import EntryPoint
from app.core.crypto import CaseCrypto
from app.core.http import DbConn
from app.core.packs import MergedPack


class AnsweredQuestions(Protocol):
    async def __call__(self, case_id: uuid.UUID, request: Request, access: CaseAccess, conn: DbConn) -> tuple[int, int]:
        """(questions answered, questions to answer): what the writing screens show."""
        ...


answered_questions: EntryPoint[AnsweredQuestions] = EntryPoint("answered_questions")


class AnsweredCount(Protocol):
    async def __call__(
        self, conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
    ) -> tuple[int, int]:
        """(questions answered, questions to answer), by the writing slice's rule, on the caller's connection."""
        ...


# Once filled this is used in place of `answered_questions`, and by the case's current step too.
answered_count: EntryPoint[AnsweredCount] = EntryPoint("answered_count")
