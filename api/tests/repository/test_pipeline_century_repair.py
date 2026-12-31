"""Dates stored a century early before the two-digit-year fix are put right once (N-005, migration 0152).

Only what nobody has checked changes: a suggested fact or a record entry whose century was chosen by the
software, where the same day a century later is still not after the day the papers were received.
"""

from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from typing import cast

import psycopg

from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"


def test_only_unchecked_dates_that_were_read_a_century_early_move(admin: psycopg.Connection, seed: Seed) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    doc = seed.document(case_id)
    admin.execute("update app.documents set received_on = %s where id = %s", (dt.date(2026, 1, 10), doc))
    page_id = seed.page(case_id, doc, 1)

    def fact(when: dt.date, basis: str, status: str = "suggested") -> uuid.UUID:
        return insert_fact(admin, case_id, page_id, "consultation", event_date=when, date_basis=basis, status=status)

    early = dt.date(1924, 3, 4)
    wrong = fact(early, "printed_century")
    checked = fact(early, "printed_century", status="verified")
    printed_in_full = fact(early, "printed")
    truly_old = fact(dt.date(1987, 3, 4), "printed_century")
    entry = admin.execute(
        "insert into app.record_entries"
        " (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis, extraction_version)"
        " values (%s, (select bundle_id from app.cases where id = %s), 'consultation', 1, 1, %s,"
        " 'printed_century', 'v1') returning id",
        (page_id, case_id, early),
    ).fetchone()
    assert entry is not None

    (script,) = MIGRATIONS.glob("0152_pipeline_*.sql")
    for _ in range(2):  # safe to run again
        admin.execute(script.read_text())

    def day(table: str, row: object) -> dt.date:
        found = admin.execute(f"select event_date from app.{table} where id = %s", (row,)).fetchone()
        assert found is not None
        return cast(dt.date, found[0])

    assert day("facts", wrong) == dt.date(2024, 3, 4)
    assert day("facts", checked) == early, "the expert's own check is never rewritten"
    assert day("facts", printed_in_full) == early
    assert day("facts", truly_old) == dt.date(1987, 3, 4)
    assert day("record_entries", entry[0]) == dt.date(2024, 3, 4)
