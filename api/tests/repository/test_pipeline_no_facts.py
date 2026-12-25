"""N-001: a page we listed no facts from is named by the bundle summary, and a page whose read failed is told
apart from one where nothing was found. Page numbers only (rule 6). Repository level: the summary route only
passes these lists on."""

from __future__ import annotations

import psycopg
import pytest

from app.features.pipeline import repo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_pages_with_no_facts_are_named_and_told_apart(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    document = seed.document(case_id)
    pages = {n: seed.page(case_id, document, n) for n in range(1, 18)}

    def analysed(n: int, reason: str | None = None, *, failed_marker: bool = False) -> None:
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, reason, extracted_at, entries_failed_at)"
            " values (%s, (select bundle_id from app.cases where id = %s), %s, now(),"
            " case when %s then now() end)",
            (pages[n], case_id, reason, failed_marker),
        )

    def fact(n: int, status: str = "suggested", withdrawn: str | None = None) -> None:
        row = admin.execute(
            "insert into app.facts (case_id, page_id, kind, value, word_ids, bbox)"
            " values (%s, %s, 'k1', 'x', '{p1w1}', '{}') returning id",
            (case_id, pages[n]),
        ).fetchone()
        assert row is not None
        if status != "suggested":
            admin.execute(
                "update app.facts set status = %s, withdrawn_reason = %s where id = %s",
                (status, withdrawn, row[0]),
            )

    analysed(1)
    fact(1)  # has a fact: not listed
    analysed(2, "no_facts")
    analysed(3, "invalid_output", failed_marker=True)
    analysed(4, "not_in_words")  # every fact it gave was refused
    analysed(5, "few_words")
    analysed(6)  # read, nothing to list
    analysed(7)
    fact(7, "rejected")  # the expert said no: it was listed
    analysed(8, "no_facts")
    fact(8, "rejected", "replaced")  # superseded by a re-read that listed nothing
    analysed(9, "ocr_failed")
    analysed(10, "no_facts")
    admin.execute("update app.pages set quarantined = true where id = %s", (pages[10],))
    analysed(11, "not_in_words")
    fact(11)  # some refused, some kept: not listed
    analysed(13, "no_facts")
    fact(13, "rejected", "reread")  # turned and read again, and the new reading listed nothing
    analysed(14)
    fact(14, "rejected", "split")  # its two halves list the facts
    analysed(15)
    fact(15, "rejected", "duplicate")
    fact(15)  # the one of the two that stays
    analysed(16, "no_facts")
    fact(16, "rejected", "duplicate")
    fact(16, "rejected", "reread")  # the copy that stayed went when the page was read again: nothing is left
    analysed(17)
    fact(17, "rejected", "duplicate")
    fact(17, "rejected")  # the expert said no to the copy that stayed: it was listed
    # page 12 is not read yet: it is in `unread_pages`, not here

    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        failed, empty = await repo.no_fact_pages(conn, case_id)

    assert failed == [3, 4, 9]
    assert empty == [2, 5, 6, 8, 13, 16]


async def test_a_case_with_no_pages_lists_none(seed: Seed, admin_dsn: str) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await repo.no_fact_pages(conn, case_id) == ([], [])
