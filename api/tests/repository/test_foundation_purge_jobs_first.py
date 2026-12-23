"""delete_case's purge removes a case's jobs before the rows a running job writes: a letter step that
finishes late then finds its job gone and rolls back, leaving no issue or question behind."""

from __future__ import annotations

import psycopg
import pytest


@pytest.mark.parametrize("table", ["focus_issues", "questions"])
def test_jobs_are_purged_before_what_a_late_letter_step_writes(admin: psycopg.Connection, table: str) -> None:
    row = admin.execute("select app.case_purge_order()").fetchone()
    assert row is not None
    order = row[0]
    assert order.index("jobs") < order.index(table), order
