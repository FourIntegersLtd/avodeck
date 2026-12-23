"""Slice G: nothing from after serving is opened on a case with no served report (N-046, A-16), and the report
rows slice G writes take turns with slice F's builds (R-14).

The route functions are called directly, so these run without the local sign-in service.
"""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from typing import Any

import psycopg
import pytest
from fastapi import Response
from psycopg import AsyncConnection

from app.core.db import Database
from app.core.errors import ApiError
from app.core.jobs import JobContext
from app.features.after_serving.jobs import build_supplementary
from app.features.after_serving.routes_new_material import (
    NewOpposingReport,
    check_new_pages,
    register_opposing_report,
)
from app.features.after_serving.routes_questions import NewRound, next_version_no, open_round
from tests.fixtures.test_after_serving_world import (  # noqa: F401
    World,
    aconn,
    combo,
    mailer,
    model,
    ocr,
    pack_of,
    reads,
    served,
    services,
    storage,
    worker_db,
    world,
)

pytestmark = pytest.mark.anyio


async def test_an_unserved_case_takes_no_questions_other_report_or_new_page_check(
    admin: psycopg.Connection, aconn: AsyncConnection, world: World
) -> None:
    access: Any = None
    attempts = (
        open_round(
            world.case,
            NewRound(received_on=date(2026, 3, 16), document_id=world.records, answers_due_on=date(2026, 4, 20)),
            access,
            aconn,
            pack_of(world.combo),
            Response(),
        ),
        register_opposing_report(
            world.case, NewOpposingReport(document_id=world.records, received_on=date(2026, 4, 2)), access, aconn
        ),
        check_new_pages(world.case, access, aconn),
    )
    for attempt in attempts:
        with pytest.raises(ApiError) as refused:
            await attempt
        assert refused.value.code == "not_served"
    for table in ("written_question_rounds", "opposing_reports", "jobs"):
        row = admin.execute(f"select count(*) from app.{table} where case_id = %s", (world.case,)).fetchone()  # noqa: S608
        assert row is not None and row[0] == 0, table


async def _waits_for_the_build_lock(admin_dsn: str, case: uuid.UUID, work: Any) -> None:
    """While another report build of this case holds its turn, `work` waits; it finishes once that ends."""
    key = f"report_build:{case}"
    async with await AsyncConnection.connect(admin_dsn) as other:
        await other.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
        task = asyncio.ensure_future(work)
        waiting = False
        for _ in range(600):
            if task.done():
                break
            cur = await other.execute(
                "select 1 from pg_locks where locktype = 'advisory' and not granted and objsubid = 1"
                " and ((classid::bigint << 32) | objid::bigint) = hashtextextended(%s, 0)",
                (key,),
            )
            if await cur.fetchone():
                waiting = True
                break
            await asyncio.sleep(0.05)
        await other.rollback()
    await task
    assert waiting, "it did not take the report build lock"


async def test_the_supplementary_draft_takes_turns_with_report_builds(
    admin_dsn: str, worker_db: Database, served: World
) -> None:
    ctx = JobContext(worker_db, uuid.uuid4(), served.case, "build_supplementary", 1)
    await _waits_for_the_build_lock(admin_dsn, served.case, build_supplementary(ctx))


async def test_the_answers_version_number_takes_turns_with_report_builds(
    admin_dsn: str, aconn: AsyncConnection, served: World
) -> None:
    async def number() -> None:
        async with aconn.transaction():
            assert await next_version_no(aconn, served.case) == 2

    await _waits_for_the_build_lock(admin_dsn, served.case, number())
