"""A two-digit year is read back from the day the papers were received, for every slice (N-005).

Read as the restricted role (rule 9).
"""

from __future__ import annotations

import datetime as dt

import psycopg
import pytest

from app.core.contracts.fact_dates import case_anchor, received_day
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_the_anchor_is_the_day_the_papers_were_received(
    api_dsn: str, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status="active", packs=combo.case_row())

    async def anchors() -> tuple[dt.date, dt.date]:
        async with await psycopg.AsyncConnection.connect(api_dsn) as conn:
            await conn.execute("select set_config('app.person_id', %s, true)", (str(expert),))
            return await case_anchor(conn, case), await received_day(conn, case)

    today = dt.date.today()
    assert await anchors() == (today, today)  # no papers yet

    first, later = seed.document(case), seed.document(case)
    admin.execute("update app.documents set received_on = '2024-03-05' where id = %s", (first,))
    admin.execute("update app.documents set received_on = '2024-11-20' where id = %s", (later,))
    # A date printed on a page before the papers arrived does not move the anchor.
    page = seed.page(case, first, 1)
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, printed_dates) values"
        " (%s, (select bundle_id from app.cases where id = %s), array['1998-01-02'::date])",
        (page, case),
    )
    assert await anchors() == (dt.date(2024, 11, 20), dt.date(2024, 11, 20))

    admin.execute("update app.documents set received_on = %s where id = %s", (today + dt.timedelta(days=30), later))
    assert await anchors() == (today, today)  # never after today
