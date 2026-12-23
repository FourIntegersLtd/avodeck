"""The step bar's "questions answered" comes from slice E's registered count, by the write screen's own rule."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import AsyncConnection

import app.features.write  # noqa: F401  (registers the count)
from app.core.contracts.step_meters import answered_count
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.packs import default_library
from app.features.write.lint_store import BODY
from tests.support.contracts import add_question
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_the_registered_count_is_answered_of_answerable_questions(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert: uuid.UUID = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active", packs=LAUNCH.case_row())
    questions = [add_question(admin, case, number=n, status="confirmed") for n in (1, 2, 3)]
    add_question(admin, case, number=4, status="suggested")  # not answerable, not counted
    admin.execute("update app.questions set kind = 'breach' where case_id = %s", (case,))
    crypto = CaseCrypto(LocalKeyProvider.generate())
    pack = default_library().combine(*LAUNCH.codes)

    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        # Words and a view; words with no view; an empty box with a view.
        for question, words, view in zip(
            questions, ("My view.", "My view.", ""), ("at_limit", None, "at_limit"), strict=True
        ):
            body = await crypto.encrypt(conn, case, words.encode(), purpose=BODY)
            await conn.execute(
                "insert into app.opinions (case_id, question_id, body, view) values (%s, %s, %s, %s)",
                (case, question, body, view),
            )
        assert await answered_count.get()(conn, crypto, case, pack) == (1, 3)
