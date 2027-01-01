"""Arranging the page states and events the report's page manifest is made from (ADR 0050)."""

from __future__ import annotations

import uuid

import psycopg

from tests.fixtures.report.world import World

STEPS = ("words_available", "extracted", "checked")


def check_page(admin: psycopg.Connection, page: uuid.UUID) -> None:
    for state in STEPS:
        admin.execute("update app.pages set state = %s where id = %s", (state, page))


def fail_page(admin: psycopg.Connection, page: uuid.UUID) -> None:
    admin.execute("update app.pages set state = 'failed', state_reason = 'ocr_failed' where id = %s", (page,))


def ready_case(admin: psycopg.Connection, case: uuid.UUID) -> None:
    admin.execute("update app.cases set processing_state = 'ready' where id = %s", (case,))


def processed(admin: psycopg.Connection, w: World, *, failed: tuple[int, ...] = ()) -> None:
    for n, page in enumerate(w.pages, start=1):
        (fail_page if n in failed else check_page)(admin, page)
    ready_case(admin, w.case)


def own_eyes(
    admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID, outcome: str = "legible"
) -> None:
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome)"
        " values (%s, %s, %s, 0, %s, %s)",
        (case, page, person, "b" * 64, outcome),
    )


def region(admin: psycopg.Connection, page: uuid.UUID) -> uuid.UUID:
    admin.execute(  # a region names words of its page
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 2, 'w2', 'x'::bytea, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
        " from app.pages where id = %s on conflict do nothing",
        (page,),
    )
    row = admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w2}', 'not_asked') returning id",
        (page,),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def disposition(
    admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID, rid: uuid.UUID, what: str
) -> None:
    admin.execute(
        "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
        " values (%s, %s, %s, 0, %s, %s)",
        (case, page, person, rid, what),
    )


def needs(admin: psycopg.Connection, fact: uuid.UUID, *items: str) -> None:
    admin.execute("update app.facts set needs_resolution = %s where id = %s", (list(items), fact))


def cite_page(admin: psycopg.Connection, w: World, page: uuid.UUID, fact: uuid.UUID, version: uuid.UUID) -> None:
    """A citation printed in the draft `version`: what makes a page relied on."""
    row = admin.execute(
        "insert into app.report_paragraphs (case_id, report_version_id, para_no, section, content_control_id, text)"
        " values (%s, %s, (select count(*) + 1 from app.report_paragraphs where report_version_id = %s),"
        " 'zz_section', gen_random_uuid()::text, %s) returning id",
        (w.case, version, version, b"x"),
    ).fetchone()
    assert row is not None
    admin.execute(
        "insert into app.citations (case_id, report_version_id, paragraph_id, cite_no, fact_id, fact_version,"
        " page_id, value_snapshot, quote_verbatim) values (%s, %s, %s,"
        " (select count(*) + 1 from app.citations where report_version_id = %s), %s, 1, %s, %s, %s)",
        (w.case, version, row[0], version, fact, page, b"x", b"x"),
    )
