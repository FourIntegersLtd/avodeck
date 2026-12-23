"""N-041: Today counts the questions the write screen still calls unanswered, by the same rule."""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.packs import default_library
from app.features.write.routes_opinion import OpinionIn, _write
from app.features.write.routes_progress import count_answered
from app.features.write.today import questions_without_opinion
from tests.support.contracts import add_question
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CLIP_ONLY = "[[clip:1]]"


async def test_today_counts_what_the_write_screen_calls_unanswered(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert: uuid.UUID = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active", packs=LAUNCH.case_row())
    questions = [add_question(admin, case, number=n, status="confirmed") for n in range(1, 8)]
    admin.execute("update app.questions set kind = 'breach' where case_id = %s", (case,))
    causation, saved_before = questions[4], questions[5]
    admin.execute("update app.questions set kind = 'causation' where id = %s", (causation,))
    crypto = CaseCrypto(LocalKeyProvider.generate())
    jurisdiction, case_type, specialty = LAUNCH.codes
    card = CaseCard(
        case_id=case, label="A case", organisation_id=org, organisation_name=None, organisation_kind=None,
        status="active", stage=None, due_date=None, party_role=None, jurisdiction=jurisdiction,
        case_type=case_type, specialty=specialty, your_role=None, on_hold=False,
    )  # fmt: skip

    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(expert),))
        saved = [
            (questions[0], "My view.", "at_limit"),  # answered
            (questions[1], "My view.", None),  # words, no view
            (questions[2], "  ", "at_limit"),  # a view over an empty box
            (questions[3], CLIP_ONLY, "at_limit"),  # a clipping is not words
            (causation, "My view.", None),  # answered: no views are asked for
            (saved_before, "My view.", "at_limit"),
        ]  # questions[6] has nothing
        for question, body, view in saved:
            await _write(conn, crypto, case, question, None, OpinionIn(body=body, view=view))
        # A row saved before the column existed says nothing about its words: its view speaks for it.
        await conn.execute("update app.opinions set has_words = null where question_id = %s", (saved_before,))

        [item] = await questions_without_opinion(conn, [card])
        answered, total = await count_answered(conn, crypto, case, default_library().combine(*LAUNCH.codes))

    assert (answered, total) == (3, 7)
    assert item.count == total - answered


# R3-04: opinions saved before the column existed are filled in from the sealed body's length.
BACKFILL = Path(__file__).parents[3] / "supabase/migrations/0515_write_opinion_has_words_backfill.sql"


async def test_the_backfill_says_an_empty_box_has_no_words_and_touches_nothing_else(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert: uuid.UUID = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active", packs=LAUNCH.case_row())
    empty, written = (add_question(admin, case, number=n, status="confirmed") for n in (1, 2))
    crypto = CaseCrypto(LocalKeyProvider.generate())
    state = (
        "select question_id, has_words, version, updated_at,"
        " (select count(*) from app.opinion_versions v where v.opinion_id = o.id)"
        " from app.opinions o where case_id = %s"
    )

    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(expert),))
        async with conn.transaction(force_rollback=True):
            await _write(conn, crypto, case, empty, None, OpinionIn(body="", view="at_limit"))
            await _write(conn, crypto, case, written, None, OpinionIn(body="My view.", view="at_limit"))
            await conn.execute("update app.opinions set has_words = null where case_id = %s", (case,))
            before = {r[0]: r[2:] for r in await (await conn.execute(state, (case,))).fetchall()}
            await conn.execute(BACKFILL.read_text())
            after = {r[0]: r[1:] for r in await (await conn.execute(state, (case,))).fetchall()}

    assert {q: r[0] for q, r in after.items()} == {empty: False, written: True}
    assert {q: r[1:] for q, r in after.items()} == before
