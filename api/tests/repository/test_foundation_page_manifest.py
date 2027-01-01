"""The signed page manifests (migration 0623): append-only, and removed with the case."""

from __future__ import annotations

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from tests.support.contracts import add_report_version
from tests.support.seed import Seed


def test_deleting_a_case_removes_the_manifest(admin: psycopg.Connection, worker_dsn: str, seed: Seed) -> None:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "owner"})
    case = seed.case(org, expert)
    version = add_report_version(admin, case)
    admin.execute(
        "insert into app.report_page_manifests (report_version_id, case_id, revision_number, manifest_hash,"
        " manifest_rows) values (%s, %s, 0, %s, %s)",
        (version, case, "a" * 64, Jsonb([])),
    )
    for sql in ("update app.report_page_manifests set revision_number = 9", "delete from app.report_page_manifests"):
        with pytest.raises(psycopg.Error, match="append-only"):
            admin.execute(f"{sql} where case_id = %s", (case,))
    assert "report_page_manifests" in CASE_TABLES
    row = admin.execute("select app.case_purge_order()").fetchone()
    assert row is not None and list(row[0]) == list(PURGE_ORDER)
    assert PURGE_ORDER.index("report_page_manifests") < PURGE_ORDER.index("report_versions")
    seed.case_status(case, "processing")
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        purged = conn.execute("select app.purge_case(%s)", (case,)).fetchone()
    assert purged is not None and purged[0]["report_page_manifests"] == 1
