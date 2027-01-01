"""A fixture page's picture version and served receipt, for tests that mark a page read (P1b). Made-up ids only."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg


def _words_read(admin: psycopg.Connection, pages: list[uuid.UUID]) -> None:
    """A current text version for each page that has none, read from its current picture: the blind-read gate opens
    only for the picture the page's words came from."""
    admin.execute(
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) select v.case_id, v.page_id, v.id, %s, 0, 'zz:words:' || v.id from app.page_source_versions v"
        " where v.page_id = any(%s) and v.superseded_at is null and not exists (select 1 from app.page_text_versions t"
        " where t.page_id = v.page_id and t.superseded_at is null)",
        (bytes(32), pages),
    )


def version_page(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID) -> uuid.UUID:
    """The page's current source version, made as the pipeline would if it has none, with its words read."""
    row = admin.execute(
        "select id from app.page_source_versions where page_id = %s and superseded_at is null", (page,)
    ).fetchone()
    if row is None:
        row = admin.execute(
            "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, %s) returning id",
            (case, page, f"zz:{uuid.uuid4()}"),
        ).fetchone()
    assert row is not None
    _words_read(admin, [page])
    return uuid.UUID(str(row[0]))


def page_of(admin: psycopg.Connection, case: uuid.UUID, page_no: int) -> uuid.UUID:
    row = admin.execute(
        "select p.id from app.pages p join app.cases c on c.bundle_id = p.bundle_id"
        " where c.id = %s and p.bundle_page_no = %s",
        (case, page_no),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def shown(admin: psycopg.Connection, case: uuid.UUID, page_no: int, person: uuid.UUID) -> str:
    """The version id of the page, with the receipt the image route would have written for this person."""
    page = page_of(admin, case, page_no)
    version = version_page(admin, case, page)
    admin.execute(
        "insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id)"
        " select page_id, case_id, %s, id from app.page_source_versions where id = %s on conflict do nothing",
        (person, version),
    )
    return str(version)


def served(admin: psycopg.Connection, pages: list[uuid.UUID], person: uuid.UUID) -> None:
    """The receipts of these pages for this person, each for the page's current version (made if it has none)."""
    admin.execute(
        "insert into app.page_source_versions (case_id, page_id, source_event)"
        " select (select c.id from app.cases c where c.bundle_id = p.bundle_id order by c.created_at, c.id limit 1),"
        " p.id, 'zz:served' from app.pages p where p.id = any(%s) and not exists (select 1 from"
        " app.page_source_versions v where v.page_id = p.id and v.superseded_at is null)",
        (pages,),
    )
    _words_read(admin, pages)
    admin.execute(
        "insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id)"
        " select page_id, case_id, %s, id from app.page_source_versions"
        " where page_id = any(%s) and superseded_at is null on conflict do nothing",
        (person, pages),
    )


ADMIN_DSN = ""  # set by conftest's `test_database_dsns`, so that a call site needs no database fixture of its own


def read_body(case: uuid.UUID, page_no: int, dwell: int = 30) -> dict[str, Any]:
    """The body of `POST .../pages/{n}/read` for whoever on the case sends it: the named expert and every case member
    have the receipt the image route would have written. A page the case does not have gets a made-up version."""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        people = admin.execute(
            "select named_expert_id from app.cases where id = %s"
            " union select person_id from app.case_members where case_id = %s",
            (case, case),
        ).fetchall()
        versions = [shown(admin, case, page_no, person) for (person,) in people if person is not None]
    return {"dwell_seconds": dwell, "source_version_id": versions[0]}


def backfilled(admin: psycopg.Connection, pages: list[uuid.UUID]) -> None:
    """The pages as the backfill left them: a legacy picture version with its words read, so that a read naming no
    version still opens them."""
    admin.execute(
        "insert into app.page_source_versions (case_id, page_id, source_event, legacy)"
        " select (select c.id from app.cases c where c.bundle_id = p.bundle_id order by c.created_at, c.id limit 1),"
        " p.id, 'backfill:zz', true from app.pages p where p.id = any(%s) and not exists (select 1 from"
        " app.page_source_versions v where v.page_id = p.id and v.superseded_at is null)",
        (pages,),
    )
    _words_read(admin, pages)
