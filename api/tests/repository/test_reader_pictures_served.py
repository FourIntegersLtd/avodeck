"""Slice B, P1b (migration 0250; ninth review 3.1, 3.2 and 7.4 row (r)).

- `page_pictures_served`: `(page_id, person_id, source_version_id)` once, with its case and `first_served_at`; the
  version is the page's own; the running app cannot change or remove a row; each person sees their own.
- `page_reads.source_version_id`: nullable, the page's own version, `on delete restrict`, in the hash chain of new
  rows. A read written without one keeps its null and still verifies.
- An entry read is one for each version of the page.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.reader import repo
from tests.support.db import scope_for
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, Any]:
    expert, assistant = seed.person(), seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    doc = seed.document(case)
    page, other = seed.page(case, doc, 1), seed.page(case, doc, 2)
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "page": page,
        "version": version_page(admin, case, page),
        "other_version": version_page(admin, case, other),
    }


def supersede(admin: psycopg.Connection, w: dict[str, Any], version: uuid.UUID) -> uuid.UUID:
    admin.execute("update app.page_source_versions set superseded_at = now() where id = %s", (version,))
    return version_page(admin, w["case"], w["page"])


def chain_ok(admin: psycopg.Connection, case: uuid.UUID) -> bool:
    row = admin.execute("select app.page_reads_chain_ok(%s)", (case,)).fetchone()
    assert row is not None
    return bool(row[0])


async def serve(api_db: Database, w: dict[str, Any], person: uuid.UUID, version: uuid.UUID) -> None:
    async with api_db.request(scope_for(person)) as conn:
        await repo.record_served(conn, w["case"], w["page"], person, version)


async def test_a_receipt_is_kept_once_for_each_person_and_version(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    await serve(api_db, world, world["expert"], world["version"])
    await serve(api_db, world, world["expert"], world["version"])
    new = supersede(admin, world, world["version"])
    await serve(api_db, world, world["expert"], new)
    await serve(api_db, world, world["assistant"], new)
    rows = admin.execute(
        "select person_id, source_version_id, case_id, first_served_at is not null from app.page_pictures_served"
        " where page_id = %s order by first_served_at",
        (world["page"],),
    ).fetchall()
    assert rows == [
        (world["expert"], world["version"], world["case"], True),
        (world["expert"], new, world["case"], True),
        (world["assistant"], new, world["case"], True),
    ]


async def test_a_receipt_of_another_pages_version_is_refused(api_db: Database, world: dict[str, Any]) -> None:
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await serve(api_db, world, world["expert"], world["other_version"])


async def test_the_app_cannot_change_remove_or_borrow_a_receipt(api_db: Database, world: dict[str, Any]) -> None:
    await serve(api_db, world, world["expert"], world["version"])
    for sql in ("update app.page_pictures_served set first_served_at = now()", "delete from app.page_pictures_served"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with api_db.request(scope_for(world["expert"])) as conn:
                await conn.execute(sql)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # a receipt in another person's name
        async with api_db.request(scope_for(world["assistant"])) as conn:
            await repo.record_served(conn, world["case"], world["page"], world["expert"], world["version"])
    async with api_db.request(scope_for(world["assistant"])) as conn:
        cur = await conn.execute("select count(*) from app.page_pictures_served where page_id = %s", (world["page"],))
        assert await cur.fetchone() == (0,)


async def test_a_legacy_read_keeps_its_null_version_and_the_chain_covers_new_ones(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await repo.record_read(conn, world["case"], world["page"], world["expert"], 5)
    legacy = admin.execute("select id, hash from app.page_reads where page_id = %s", (world["page"],)).fetchone()
    assert legacy is not None
    async with api_db.request(scope_for(world["expert"])) as conn:
        await repo.record_read(conn, world["case"], world["page"], world["expert"], 5, version=world["version"])
    assert admin.execute(
        "select source_version_id from app.page_reads where page_id = %s order by seq", (world["page"],)
    ).fetchall() == [(None,), (world["version"],)]
    assert admin.execute("select hash from app.page_reads where id = %s", (legacy[0],)).fetchone() == (legacy[1],)
    assert chain_ok(admin, world["case"])

    admin.execute("alter table app.page_reads disable trigger page_reads_append_only")
    try:  # a version swapped, or taken away, after the read was written shows
        for other in (None, supersede(admin, world, world["version"])):
            admin.execute(
                "update app.page_reads set source_version_id = %s where seq = 2 and case_id = %s",
                (other, world["case"]),
            )
            assert not chain_ok(admin, world["case"])
    finally:
        admin.execute("alter table app.page_reads enable trigger page_reads_append_only")


async def test_a_read_of_another_pages_version_is_refused_and_a_read_version_stays(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        async with api_db.request(scope_for(world["expert"])) as conn:
            await repo.record_read(
                conn, world["case"], world["page"], world["expert"], 5, version=world["other_version"]
            )
    async with api_db.request(scope_for(world["expert"])) as conn:
        await repo.record_read(conn, world["case"], world["page"], world["expert"], 5, version=world["version"])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        admin.execute("delete from app.page_source_versions where id = %s", (world["version"],))


async def test_an_entry_read_is_added_once_for_each_version(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async def once(version: uuid.UUID) -> bool:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await repo.record_read_once(
                conn, world["case"], world["page"], world["expert"], 5, via="entry", version=version
            )

    assert await once(world["version"]) is True
    assert await once(world["version"]) is False
    assert await once(supersede(admin, world, world["version"])) is True


MIGRATION = Path(__file__).parents[3] / "supabase/migrations/0250_reader_version_reads.sql"


def test_an_earlier_receipt_is_carried_only_when_the_picture_sent_must_have_been_the_backfilled_one(
    admin: psycopg.Connection, seed: Seed
) -> None:
    """Runs 0250's own statement over receipts of the earlier shape, then rolls it all back."""
    found = re.search(r"insert into app\.page_pictures_served .*?;", MIGRATION.read_text(), re.S)
    assert found is not None
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    doc = seed.document(case)
    kinds = ("unchanged", "turned", "straightened", "replaced", "new_picture", "not_backfilled")
    pages = {kind: seed.page(case, doc, n) for n, kind in enumerate(kinds, start=1)}
    versions = {kind: version_page(admin, case, page) for kind, page in pages.items()}
    with admin.transaction(force_rollback=True):
        admin.execute(
            "update app.page_source_versions set legacy = true where id = any(%s)",
            ([v for kind, v in versions.items() if kind != "not_backfilled"],),
        )
        admin.execute("update app.pages set rotation = 90 where id = %s", (pages["turned"],))
        admin.execute("update app.pages set straightened = true where id = %s", (pages["straightened"],))
        admin.execute(
            "insert into app.page_replacements (case_id, page_id, document_id, requested_by, bundle_id)"
            " select %s, %s, %s, %s, bundle_id from app.cases where id = %s",
            (case, pages["replaced"], seed.document(case), expert, case),
        )
        admin.execute(
            "update app.page_source_versions set superseded_at = now() where id = %s", (versions["new_picture"],)
        )
        version_page(admin, case, pages["new_picture"])
        admin.execute(
            "create table app.page_pictures_served_0233 as select p as page_id, %s::uuid as person_id,"
            " timestamptz '2026-12-01 10:00+00' as created_at from unnest(%s::uuid[]) p",
            (expert, list(pages.values())),
        )
        admin.execute(found.group(0))
        rows = admin.execute(
            "select page_id, source_version_id, case_id, first_served_at = timestamptz '2026-12-01 10:00+00'"
            " from app.page_pictures_served where person_id = %s",
            (expert,),
        ).fetchall()
    assert rows == [(pages["unchanged"], versions["unchanged"], case, True)]
