"""N-005: the day the bundle was received, from the case's documents (never after today)."""

from __future__ import annotations

import datetime as dt

import psycopg
import pytest

from app.core.db import Database
from app.features.pipeline import repo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_the_received_day_is_the_latest_given_or_else_the_upload_day(
    admin: psycopg.Connection, seed: Seed, admin_dsn: str
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    first = seed.document(case)
    admin.execute("update app.documents set received_on = %s where id = %s", (dt.date(2020, 5, 1), first))
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await repo.received_day(conn, case) == dt.date(2020, 5, 1)
        second = seed.document(case)  # no date given: the day it was uploaded counts
        admin.execute("update app.documents set created_at = %s where id = %s", ("2021-03-04T10:00:00Z", second))
        assert await repo.received_day(conn, case) == dt.date(2021, 3, 4)
