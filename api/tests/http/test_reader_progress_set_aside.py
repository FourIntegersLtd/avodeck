"""How many pages are left to read (audit row FR-05): a page set aside (a copy the expert confirmed, one a clearer copy
replaced, or a quarantined one) is not one to read, so it is not in the count nor among the unread pages, as the final
check already has it (`core/contracts/set_aside.py`). A copy that is only suggested still counts."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.reader import repo
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_pages_set_aside_are_not_left_to_read(
    seed: Seed, client_for: Any, admin: psycopg.Connection, api_db: Database
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    doc = seed.document(case)
    pages = {n: seed.page(case, doc, n) for n in range(1, 7)}
    for copy, status in ((2, "confirmed"), (3, "suggested")):
        admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (pages[1], pages[copy]))
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
            " select id, bundle_id, %s from app.pages where id = %s",
            (status, pages[copy]),
        )
    admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (pages[5], pages[4]))
    for read in (1, 2):  # the copy was read before it was confirmed: that read is not counted either
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 20)",
            (case, pages[read], expert),
        )

    client = await client_for(expert)
    base = f"/v1/cases/{case}"
    progress = (await client.get(f"{base}/progress")).json()
    assert (progress["read"], progress["total"]) == (1, 4)
    unread = (await client.get(f"{base}/pages", params={"filter": "unread"})).json()["pages"]
    assert [p["page_no"] for p in unread] == [3, 5, 6]
    assert progress["total"] - progress["read"] == len(unread)
    assert [p["page_no"] for p in (await client.get(f"{base}/pages")).json()["pages"]] == [1, 2, 3, 4, 5, 6]  # kept
    async with api_db.request(scope_for(expert)) as conn:
        assert (await repo.progress_many(conn, [case], expert))[case][:2] == (1, 4)  # Today counts the same way
