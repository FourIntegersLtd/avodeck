"""Slice A, R3-02: "Your bundle is ready" is claimed only when nothing in the bundle is still waiting to be
read, so a first upload that finishes while a second is unread does not take the second's notice."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.features.pipeline import repo
from tests.repository.test_pipeline_summary import document, page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def case_id(seed: Seed) -> uuid.UUID:
    expert = seed.person()
    return seed.case(seed.org(members={expert: "owner"}), expert, status="processing")


def scanned(admin: psycopg.Connection, case_id: uuid.UUID, doc: uuid.UUID) -> None:
    admin.execute(
        "insert into app.document_scans (document_id, bundle_id, clean)"
        " values (%s, (select bundle_id from app.cases where id = %s), true)",
        (doc, case_id),
    )


def split(admin: psycopg.Connection, case_id: uuid.UUID, doc: uuid.UUID, number: int) -> uuid.UUID:
    made = page(admin, case_id, doc, number)
    admin.execute("update app.pages set image_path = 'page' where id = %s", (made,))
    admin.execute("update app.document_scans set split_at = clock_timestamp() where document_id = %s", (doc,))
    return made


def read(admin: psycopg.Connection, case_id: uuid.UUID, page_id: uuid.UUID) -> None:
    admin.execute("update app.pages set text_source = 'ocr' where id = %s", (page_id,))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, extracted_at)"
        " values (%s, (select bundle_id from app.cases where id = %s), now())",
        (page_id, case_id),
    )


async def claim(admin_dsn: str, case_id: uuid.UUID) -> bool:
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        return await repo.claim_ready_notice(conn, case_id)


async def test_one_notice_follows_the_last_of_two_overlapping_uploads(
    case_id: uuid.UUID, admin: psycopg.Connection, admin_dsn: str
) -> None:
    first = document(admin, case_id, version=1, name="first.pdf")
    scanned(admin, case_id, first)
    one = split(admin, case_id, first, 1)

    second = document(admin, case_id, version=2, name="second.pdf")
    scanned(admin, case_id, second)
    read(admin, case_id, one)
    assert await claim(admin_dsn, case_id) is False, "the second file is not split yet"

    two = split(admin, case_id, second, 2)
    assert await claim(admin_dsn, case_id) is False, "the second file's page is not read yet"
    admin.execute("update app.pages set text_source = 'ocr' where id = %s", (two,))
    assert await claim(admin_dsn, case_id) is False, "its words are read but nothing is extracted yet"

    admin.execute("update app.pages set text_source = null where id = %s", (two,))
    read(admin, case_id, two)
    assert await claim(admin_dsn, case_id) is True
    assert await claim(admin_dsn, case_id) is False


async def test_a_lost_page_and_a_file_that_would_not_open_do_not_hold_the_notice(
    case_id: uuid.UUID, admin: psycopg.Connection, admin_dsn: str
) -> None:
    opened = document(admin, case_id, version=1, name="first.pdf")
    scanned(admin, case_id, opened)
    read(admin, case_id, split(admin, case_id, opened, 1))
    lost = split(admin, case_id, opened, 2)
    admin.execute("update app.pages set image_path = null, unreadable = true where id = %s", (lost,))
    locked = document(admin, case_id, version=1, name="locked.pdf")
    scanned(admin, case_id, locked)
    admin.execute("update app.documents set unreadable_reason = 'locked' where id = %s", (locked,))
    assert await claim(admin_dsn, case_id) is True
