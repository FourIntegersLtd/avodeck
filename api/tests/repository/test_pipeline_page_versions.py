"""Slice A: page source and text versions (migration 0180, ninth review 1 and 4.1). Made-up words."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_page_versions_support import World, make_world, sha
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def w(admin: psycopg.Connection, seed: Seed, worker_dsn: str) -> World:
    return make_world(admin, seed, worker_dsn)


def current(w: World, table: str, page: uuid.UUID) -> list[tuple[Any, ...]]:
    return w.rows(f"select id from app.{table} where page_id = %s and superseded_at is null", page)  # noqa: S608


def count(w: World, table: str) -> int:
    return len(w.rows(f"select 1 from app.{table} where case_id = %s"))  # noqa: S608


async def test_same_page_and_event_twice_gives_one_version(w: World) -> None:
    page = w.pages[0]
    assert await w.version(page) == await w.version(page)
    assert await w.text(page, "zzalpha") == await w.text(page, "zzalpha")
    assert (count(w, "page_source_versions"), count(w, "page_text_versions")) == (1, 1)


async def test_two_current_versions_for_one_page_is_refused(w: World) -> None:
    page = w.pages[0]
    source = await w.version(page)
    await w.text(page, "zzalpha")
    with pytest.raises(psycopg.errors.UniqueViolation):
        w.admin.execute(
            "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz:2')",
            (w.case_id, page),
        )
    with pytest.raises(psycopg.errors.UniqueViolation):
        w.admin.execute(
            "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
            " source_event) values (%s, %s, %s, %s, 0, 'zz:2')",
            (w.case_id, page, source, sha("x")),
        )


async def test_content_a_b_a_gives_three_versions_with_distinct_ids(w: World) -> None:
    page = w.pages[0]
    made = [
        await w.version(page, "ingest:1", "a"),
        await w.version(page, "straighten:2", "b"),
        await w.version(page, "straighten:3", "a"),
    ]
    assert len(set(made)) == 3
    assert current(w, "page_source_versions", page) == [(made[2],)]


async def test_version_of_another_page_or_case_is_refused_by_fk(w: World, seed: Seed, worker_dsn: str) -> None:
    first, second = w.pages
    source = await w.version(first)
    other = await w.version(second)
    other_case = make_world(w.admin, seed, worker_dsn)
    insert = (
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) values (%s, %s, %s, %s, 0, 'zz:1')"
    )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        w.admin.execute(insert, (w.case_id, first, other, sha("x")))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):  # a version of a page of another case
        w.admin.execute(
            "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz:3')",
            (other_case.case_id, first),
        )
    obligation = (
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key)"
        " values (%s, %s, %s, 'core', 'period') returning id"
    )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        w.admin.execute(obligation, (w.case_id, first, other))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        w.admin.execute(obligation, (other_case.case_id, first, source))
    theirs = await other_case.version(other_case.pages[0])
    mine = w.admin.execute(obligation, (w.case_id, first, source)).fetchone()
    not_mine = w.admin.execute(obligation, (other_case.case_id, other_case.pages[0], theirs)).fetchone()
    assert mine and not_mine
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        w.admin.execute(
            "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
            " values (%s, %s, %s, 'carried_to_split')",
            (w.case_id, mine[0], not_mine[0]),
        )


async def test_backfill_gives_one_legacy_version_per_page_dated_at_migration(w: World) -> None:
    assert count(w, "page_source_versions") == 0
    before = w.admin.execute("select clock_timestamp()").fetchone()
    assert before is not None
    w.admin.execute("select app.backfill_page_source_versions()")
    w.admin.execute("select app.backfill_page_source_versions()")
    rows = w.rows(
        "select page_id, source_event, legacy, picture_sha256, from_at >= %s from app.page_source_versions"
        " where case_id = %s",
        before[0],
        w.case_id,
    )
    assert sorted(rows) == sorted((p, "backfill:0180", True, None, True) for p in w.pages)
    assert count(w, "page_text_versions") == 0  # words are fingerprinted by the reconciliation job


# Call sites, through the pipeline ------------------------------------------------------------------


async def test_straighten_split_altered_each_write_a_source_version_and_reocr_a_text_version_only(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    tmp_path: Any,
) -> None:
    from app.core.ai.recordings import FixtureStore
    from app.core.contracts.pipeline import process_pages
    from app.core.packs import default_library
    from app.features.pipeline import paths
    from tests.repository.test_pipeline_straighten import Angled, scan
    from tests.repository.test_pipeline_support import empty_answer, harness
    from tests.security.test_pipeline_provenance_integrity import seal_over
    from tests.support.ai import ScriptedBedrock
    from tests.support.db import scope_for
    from tests.support.packs import LAUNCH

    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    source = default_library().combine(*LAUNCH.codes).source_types()[0]["key"]
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=FixtureStore(tmp_path),
        bedrock=ScriptedBedrock([empty_answer(source)] * 12),
    ) as h:
        pdf, polygon, size = scan(90)
        other_pdf, _, _ = scan(0)
        assert h.ocr is not None
        h.ocr.inner = Angled(polygon, size, 90)  # type: ignore[assignment]
        await h.upload(pdf)
        await h.drain()
        page = admin.execute(
            "select p.id from app.pages p join app.cases c on c.bundle_id = p.bundle_id where c.id = %s", (case_id,)
        ).fetchone()
        assert page is not None

        def events(table: str, page_id: uuid.UUID) -> list[str]:
            rows = admin.execute(
                f"select split_part(source_event, ':', 1) from app.{table} where page_id = %s order by from_at",  # noqa: S608
                (page_id,),
            ).fetchall()
            return [r[0] for r in rows]

        assert events("page_source_versions", page[0]) == ["ingest", "straighten"]
        assert events("page_text_versions", page[0]) == ["ocr"]

        async with h.api_db.request(scope_for(expert)) as conn:  # read the words again
            await process_pages(conn, case_id, [page[0]])
        await h.drain()
        assert events("page_text_versions", page[0]) == ["ocr", "ocr"]
        before = events("page_source_versions", page[0])
        assert before[:2] == ["ingest", "straighten"]

        page_file = paths.page_pdf_path(case_id, page[0])  # PV-07: the stored page file changes, nothing re-cuts it
        await seal_over(h, page_file, other_pdf)
        admin.execute("update app.pages set text_source = null where id = %s", (page[0],))
        await h.enqueue("process_pages")
        await h.drain()
        assert events("page_source_versions", page[0])[len(before) :] == ["altered"]

        split = await h.client.post(
            f"/v1/cases/{case_id}/pages/{page[0]}/split", json={"axis": "vertical", "at": 0.5, "first": "left"}
        )
        assert split.status_code < 300, split.status_code
        await h.drain()
        halves = admin.execute("select id from app.pages where split_of_page_id = %s", (page[0],)).fetchall()
        assert len(halves) == 2
        for half in halves:
            assert events("page_source_versions", half[0])[:1] == ["split"]
        assert not current_rows(admin, page[0]), "the split page's version is superseded with no successor"


def current_rows(admin: psycopg.Connection, page: uuid.UUID) -> list[Any]:
    return admin.execute(
        "select id from app.page_source_versions where page_id = %s and superseded_at is null", (page,)
    ).fetchall()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    from tests.support.files import local_storage

    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()
