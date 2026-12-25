"""WRONG-008: a page the screens show as a copy set aside is never also reported as missed.

The bundle summary counted 18 suggested copies as set aside and said the same 18 "have not been read yet"."""

from __future__ import annotations

import psycopg
import pytest

from app.features.pipeline import repo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_a_copy_shown_as_set_aside_is_not_listed_as_missed(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    document = seed.document(case_id)
    pages = {n: seed.page(case_id, document, n) for n in range(1, 11)}

    def page(n: int, *, copy: str | None = None, read: bool = False, failed: bool = False) -> None:
        admin.execute(
            "update app.pages set text_source = 'ocr', duplicate_of_page_id = %s where id = %s",
            (pages[1] if copy else None, pages[n]),
        )
        admin.execute(
            "insert into app.page_analysis"
            " (page_id, bundle_id, duplicate_status, extracted_at, entries_failed_at, reason)"
            " values (%s, (select bundle_id from app.cases where id = %s), %s, case when %s then now() end,"
            " case when %s then now() end, 'no_facts')",
            (pages[n], case_id, copy, read, failed),
        )

    page(1)
    page(2)  # words read, facts not: missed
    page(3, copy="suggested")
    page(4, copy="confirmed")
    page(5, read=True)  # read, nothing listed
    page(6, copy="suggested", read=True)
    page(7, copy="confirmed", read=True)
    page(8, read=True, failed=True)
    page(9, copy="suggested", read=True, failed=True)
    page(10, copy="confirmed", read=True, failed=True)

    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert (await repo.summary_counts(conn, case_id))[0] == 6, "all six copies are shown as set aside"
        assert await repo.unread_page_numbers(conn, case_id) == [1, 2]
        assert await repo.unread_copy_count(conn, case_id) == 1, "still offered for reading, not called missed"
        assert await repo.no_fact_pages(conn, case_id) == ([8], [5])
        # The reading itself still takes a copy nobody has confirmed (PV-09).
        assert [n for _, n in await repo.pages_to_extract(conn, case_id)] == [1, 2, 3]
        # The expert keeps the page: it is not a copy, so now it is a page that was not read.
        await conn.execute("update app.pages set duplicate_of_page_id = null where id = %s", (pages[3],))
        await conn.execute("update app.page_analysis set duplicate_status = 'kept' where page_id = %s", (pages[3],))
        assert await repo.unread_page_numbers(conn, case_id) == [1, 2, 3]


async def test_a_copy_only_a_person_suggested_stays_listed_until_the_expert_confirms_it(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    """An assistant's suggestion compares no words: a wrong one must not take a page off "Read these yourself"."""
    expert, assistant = seed.person(), seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    document = seed.document(case_id)
    pages = {n: seed.page(case_id, document, n) for n in (1, 2, 3)}
    for n, read in ((2, True), (3, False)):
        admin.execute(
            "update app.pages set text_source = 'ocr', duplicate_of_page_id = %s where id = %s", (pages[1], pages[n])
        )
        admin.execute(
            "insert into app.page_analysis"
            " (page_id, bundle_id, duplicate_status, duplicate_by, duplicate_at, extracted_at)"
            " values (%s, (select bundle_id from app.cases where id = %s), 'suggested', %s, now(),"
            " case when %s then now() end)",
            (pages[n], case_id, assistant, read),
        )
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await repo.no_fact_pages(conn, case_id) == ([], [2])
        assert await repo.unread_page_numbers(conn, case_id) == [3]
        assert await repo.unread_copy_count(conn, case_id) == 0
        await conn.execute(
            "update app.page_analysis set duplicate_status = 'confirmed' where page_id = any(%s)",
            ([pages[2], pages[3]],),
        )
        assert await repo.no_fact_pages(conn, case_id) == ([], [])
        assert await repo.unread_page_numbers(conn, case_id) == []


async def test_a_copy_of_a_page_taken_out_of_the_records_is_listed(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    """The original was set aside as not this patient's: the copy may be all that is left of what it says."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    document = seed.document(case_id)
    original, copy = seed.page(case_id, document, 1), seed.page(case_id, document, 2)
    admin.execute("update app.pages set text_source = 'ocr', duplicate_of_page_id = %s where id = %s", (original, copy))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " values (%s, (select bundle_id from app.cases where id = %s), 'suggested')",
        (copy, case_id),
    )
    admin.execute("update app.pages set quarantined = true where id = %s", (original,))
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await repo.unread_page_numbers(conn, case_id) == [2]
        assert await repo.unread_copy_count(conn, case_id) == 0


async def test_a_copy_with_no_review_status_is_still_listed(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    """A page points at an original but nothing says the copy was suggested or confirmed (no status, or no notes at
    all): the screens do not call it set aside, so it must not drop out of the pages still to read."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    document = seed.document(case_id)
    pages = {n: seed.page(case_id, document, n) for n in (1, 2, 3, 4)}
    for n in (2, 3, 4):
        admin.execute(
            "update app.pages set text_source = 'ocr', duplicate_of_page_id = %s where id = %s", (pages[1], pages[n])
        )
    for n, read in ((2, False), (4, True)):  # page 3 has no notes row
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, extracted_at)"
            " values (%s, (select bundle_id from app.cases where id = %s), case when %s then now() end)",
            (pages[n], case_id, read),
        )
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert (await repo.summary_counts(conn, case_id))[0] == 0
        assert await repo.unread_page_numbers(conn, case_id) == [2, 3]
        assert await repo.unread_copy_count(conn, case_id) == 0
        assert await repo.no_fact_pages(conn, case_id) == ([], [4])
