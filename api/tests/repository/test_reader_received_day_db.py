"""R2-09: the page detail gives the day the papers were received, so the reader reads a two-digit year back
from the same day as the server and the bundle step (`core.contracts.fact_dates.case_anchor`)."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import psycopg
import pytest

from app.core.db import Database
from app.features.reader import router
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_the_page_detail_gives_the_day_the_papers_were_received(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    document = seed.document(case)
    seed.page(case, document, 1)
    admin.execute("update app.documents set received_on = '2024-06-01' where id = %s", (document,))

    scope = scope_for(expert)
    async with api_db.request(scope) as conn:
        detail = await router.get_page(case, 1, None, conn, SimpleNamespace(person_id=expert))  # type: ignore[arg-type]

    assert detail.model_dump()["received_day"] == dt.date(2024, 6, 1)
