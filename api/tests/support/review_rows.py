"""Made-up page versions, reads and obligations, written as the local admin role. Ids only."""

from __future__ import annotations

import uuid

import psycopg

from app.core.packs import default_library


def _one(admin: psycopg.Connection, query: str, *params: object) -> uuid.UUID:
    row = admin.execute(query, params).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def new_picture(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, *, legacy: bool = False) -> uuid.UUID:
    """A new current source version of the page. Its words, if any, stay as read from the picture before."""
    admin.execute(
        "update app.page_source_versions set superseded_at = now() where page_id = %s and superseded_at is null",
        (page,),
    )
    return _one(
        admin,
        "insert into app.page_source_versions (case_id, page_id, source_event, legacy) values (%s, %s, %s, %s)"
        " returning id",
        case,
        page,
        f"zz:{uuid.uuid4()}",
        legacy,
    )


def new_words(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID) -> uuid.UUID:
    """A new current text version, read from the page's current picture."""
    admin.execute(
        "update app.page_text_versions set superseded_at = now() where page_id = %s and superseded_at is null",
        (page,),
    )
    return _one(
        admin,
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) select %s, page_id, id, %s, 0, %s from app.page_source_versions"
        " where page_id = %s and superseded_at is null returning id",
        case,
        bytes(32),
        f"zz:{uuid.uuid4()}",
        page,
    )


def new_page_version(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, *, legacy: bool = False) -> uuid.UUID:
    """A new picture and its words, as the pipeline leaves a page it has read."""
    version = new_picture(admin, case, page, legacy=legacy)
    new_words(admin, case, page)
    return version


def add_read(
    admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID, version: uuid.UUID | None
) -> None:
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
        " values (%s, %s, %s, 20, %s)",
        (case, page, person, version),
    )


def owe(
    admin: psycopg.Connection,
    case: uuid.UUID,
    page: uuid.UUID,
    version: uuid.UUID,
    origin: str = "core",
    label_key: str = "period",
) -> uuid.UUID:
    return _one(
        admin,
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key)"
        " values (%s, %s, %s, %s, %s) returning id",
        case,
        page,
        version,
        origin,
        label_key,
    )


def basis_now(admin: psycopg.Connection, case: uuid.UUID) -> str:
    """What `case_review_ledgers.core_basis` (migration 0188) holds for a case reconciled as it stands now, for a test
    that writes the ledger itself. Reads the cell and global `focus_filter` flags only."""
    row = admin.execute(
        "select coalesce((select bool_or(enabled) from app.feature_flags where key = 'focus_filter'"
        " and scope in ('global', 'cell')), false)"
        " and coalesce((select enabled from app.focus_case_choices where case_id = c.id),"
        " (select focus_review_default from app.people where id = c.named_expert_id), false),"
        " c.jurisdiction, c.case_type, c.specialty from app.cases c where c.id = %s",
        (case,),
    ).fetchone()
    assert row is not None
    on, *codes = row
    if not on:
        return "off"
    version = admin.execute(
        "select id, snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case,)
    ).fetchone()
    if version is None or "period_start" not in version[1]:
        return f"unset:{version[0] if version else ''}:"
    from app.core.contracts.focus import core_rules

    return f"on:{version[0]}:{core_rules(default_library().combine(*codes))}"


def stamp_basis(admin: psycopg.Connection, case: uuid.UUID) -> None:
    """The case's ledger, if it has one, as the pipeline would leave it after reconciling now."""
    admin.execute(
        "update app.case_review_ledgers set core_basis = %s where case_id = %s", (basis_now(admin, case), case)
    )


def give_to_copy(
    admin: psycopg.Connection, case: uuid.UUID, old: uuid.UUID, page: uuid.UUID, version: uuid.UUID
) -> uuid.UUID:
    """`old` moved to the page kept, as the pipeline leaves a confirmed copy's obligation."""
    made = owe(admin, case, page, version)
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'transferred_to_duplicate')",
        (case, old, made),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (old, case),
    )
    return made


def set_copy(admin: psycopg.Connection, page: uuid.UUID, of: uuid.UUID, status: str = "confirmed") -> None:
    """The page as a copy of `of`, as duplicate review leaves it (`suggested` until the expert confirms it)."""
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (of, page))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, %s from app.pages where id = %s"
        " on conflict (page_id) do update set duplicate_status = excluded.duplicate_status",
        (status, page),
    )


def set_quarantine(admin: psycopg.Connection, page: uuid.UUID, on: bool = True) -> None:
    """The page held as "not this person's record", or let back, as the quarantine writers leave `app.pages`."""
    admin.execute(
        "update app.pages set quarantined = %s, quarantined_at = case when %s then now() end where id = %s",
        (on, on, page),
    )
