"""Slice A: the review obligation ledger, its transfers and dispositions, and the reconciliation ledger
(migrations 0181 and 0182, ninth review 2, 4.1 and 4.3). Made-up words."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.review_obligations import open_obligations
from app.core.db import Database
from app.core.packs import default_library
from app.features.pipeline import focus_read_repo, focus_repo, review_obligations, review_reconcile
from tests.repository.test_pipeline_page_versions_support import World, make_world
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.packs import FIXTURE
from tests.support.review_rows import add_read, set_quarantine
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def w(admin: psycopg.Connection, seed: Seed, worker_dsn: str) -> World:
    return make_world(admin, seed, worker_dsn, pages=3)


async def owe(w: World, page: uuid.UUID, version: uuid.UUID, origin: str = "core", **more: Any) -> uuid.UUID | None:
    more.setdefault("label_key", "period")
    async with w.job() as conn:
        return await review_obligations.add(
            conn, case_id=w.case_id, page_id=page, source_version_id=version, origin=origin, **more
        )


def obligations(w: World, page: uuid.UUID) -> list[tuple[Any, ...]]:
    return w.rows(
        "select o.id, o.source_version_id, o.origin, o.label_key, d.kind from app.page_review_obligations o"
        " left join app.page_review_dispositions d on d.obligation_id = o.id where o.page_id = %s"
        " order by o.created_at",
        page,
    )


async def test_update_or_delete_of_obligation_transfer_or_disposition_raises(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    await owe(w, page, version)
    await w.version(page, "straighten:2", "b")  # one transfer and one disposition
    for statement in (
        "update app.page_review_obligations set label_key = 'kind' where case_id = %s",
        "delete from app.page_review_obligations where case_id = %s",
        "update app.page_review_obligation_transfers set at = now() where case_id = %s",
        "delete from app.page_review_obligation_transfers where case_id = %s",
        "update app.page_review_dispositions set at = now() where case_id = %s",
        "delete from app.page_review_dispositions where case_id = %s",
    ):
        with pytest.raises(psycopg.Error):
            w.admin.execute(statement, (w.case_id,))


async def test_deleting_the_entry_leaves_the_obligation_and_its_snapshot(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    entry = w.entry(page)
    await owe(w, page, version, entry_id=entry, entry_kind="zz_kind", entry_first_n=1, entry_last_n=2)
    w.admin.execute("delete from app.record_entries where id = %s", (entry,))
    assert w.rows(
        "select entry_id, entry_kind, entry_first_n, entry_last_n from app.page_review_obligations where case_id = %s"
    ) == [(entry, "zz_kind", 1, 2)]


async def test_deleting_a_referenced_page_or_version_is_restricted(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    await owe(w, page, version)
    with pytest.raises(psycopg.IntegrityError):
        w.admin.execute("delete from app.page_source_versions where id = %s", (version,))
    with pytest.raises(psycopg.IntegrityError):
        w.admin.execute("delete from app.pages where id = %s", (page,))


async def test_same_obligation_key_twice_gives_one_row(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    assert await owe(w, page, version) is not None
    assert await owe(w, page, version) is None
    assert len(obligations(w, page)) == 1


async def test_wordless_entry_gets_not_eligible_and_an_exception_obligation_in_one_transaction(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    entry = w.entry(page)
    focus = add_focus_version(w.admin, w.case_id, 1, w.expert)
    async with w.job() as conn:
        row = next(r for r in await focus_repo.entries_to_score(conn, w.case_id) if r.entry_id == entry)

    async def store(conn: psycopg.AsyncConnection) -> None:
        await focus_read_repo.store_not_eligible(
            conn, w.case_id, focus, row, "no_words", prompt_version="zz", job_id=uuid.uuid4()
        )

    class Stop(Exception):
        pass

    with pytest.raises(Stop):
        async with w.job() as conn:
            await store(conn)
            raise Stop
    assert not obligations(w, page)
    assert not w.rows("select 1 from app.focus_ai_reads where case_id = %s")

    async with w.job() as conn:
        await store(conn)
        await store(conn)
    assert w.rows("select status, not_eligible_reason from app.focus_ai_reads where case_id = %s") == [
        ("not_eligible", "no_words")
    ]
    assert [(r[1], r[2], r[3]) for r in obligations(w, page)] == [(version, "processing_exception", "no_words")]


async def test_straighten_carries_open_obligations_not_satisfied_ones_and_disposes_old(w: World) -> None:
    page = w.pages[0]
    old = await w.version(page)
    first = await owe(w, page, old, entry_id=uuid.uuid4())
    gone = await owe(w, page, old, "processing_exception", label_key="ocr_failed")
    w.admin.execute("select set_config('app.person_id', %s, false)", (str(w.expert),))
    w.seed.session(w.expert)
    w.admin.execute("update app.sessions set mfa_verified_at = now() where person_id = %s", (w.expert,))
    w.admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind, by_person_id)"
        " values (%s, %s, 'page_removed', %s)",
        (gone, w.case_id, w.expert),
    )
    w.admin.execute("select set_config('app.person_id', '', false)")

    new = await w.version(page, "straighten:2", "b")

    found = obligations(w, page)
    assert [(r[1], r[4]) for r in found if r[1] == old] == [(old, "transferred"), (old, "page_removed")]
    assert [(r[2], r[4]) for r in found if r[1] == new] == [("core", None)]
    assert w.rows("select from_obligation_id, kind from app.page_review_obligation_transfers where case_id = %s") == [
        (first, "carried_to_new_version")
    ]


async def test_a_read_of_the_old_version_is_not_carried(w: World, admin_dsn: str) -> None:
    """P1b adds `page_reads.source_version_id`; the column is added here and rolled back."""
    page = w.pages[0]
    old = await w.version(page)
    await owe(w, page, old)
    conn = await psycopg.AsyncConnection.connect(admin_dsn)
    try:
        await conn.execute("alter table app.page_reads add column if not exists source_version_id uuid")
        await conn.execute("alter table app.page_reads disable trigger page_reads_append_only")
        await conn.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, counts_for_citing,"
            " source_version_id) values (%s, %s, %s, 20, true, %s)",
            (w.case_id, page, w.expert, old),
        )
        assert await review_obligations.open_on_version(conn, w.case_id, old) == []
    finally:
        await conn.rollback()
        await conn.close()


async def test_split_carries_each_open_obligation_to_both_halves(w: World) -> None:
    parent = w.pages[0]
    version = await w.version(parent)
    await owe(w, parent, version, entry_id=uuid.uuid4())
    await owe(w, parent, version, "processing_exception", label_key="ocr_failed")
    halves = w.halves(parent, 4, 5)
    versions = [await w.version(h, "split:9", str(n)) for n, h in enumerate(halves)]
    async with w.job() as conn:
        await review_obligations.carry_to_split(conn, w.case_id, parent, halves)
        await review_obligations.carry_to_split(conn, w.case_id, parent, halves)
    for half, made in zip(halves, versions, strict=True):
        assert sorted((r[1], r[2]) for r in obligations(w, half)) == [
            (made, "core"),
            (made, "processing_exception"),
        ]
    assert len(w.rows("select 1 from app.page_review_obligation_transfers where case_id = %s")) == 4
    assert all(r[4] == "transferred" for r in obligations(w, parent))
    assert w.rows("select 1 from app.page_source_versions where page_id = %s and superseded_at is null", parent) == []


def confirm_copy(w: World, page: uuid.UUID, of: uuid.UUID) -> None:
    w.admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (of, page))
    w.admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, 'confirmed' from app.pages where id = %s",
        (page,),
    )


@pytest.mark.parametrize(
    ("picture", "text", "moves"), [("a", "zzalpha", True), ("b", "zzalpha", False), ("a", "zzbeta", False)]
)
async def test_duplicate_transfers_only_when_picture_and_words_both_match(
    w: World, picture: str, text: str, moves: bool
) -> None:
    kept, copy = w.pages[0], w.pages[1]
    kept_version = await w.version(kept, "ingest:1", "a")
    await w.text(kept, "zzalpha")
    copy_version = await w.version(copy, "ingest:1", picture)
    await w.text(copy, text)
    await owe(w, copy, copy_version, entry_id=uuid.uuid4())
    confirm_copy(w, copy, kept)
    async with w.job() as conn:
        assert await review_obligations.transfer_duplicate(conn, w.case_id, copy, kept) is moves
    assert [r[1] for r in obligations(w, kept)] == ([kept_version] if moves else [])
    assert [r[4] for r in obligations(w, copy)] == (["transferred"] if moves else [None])


async def test_a_copy_kept_after_all_does_not_end_the_obligation_it_gave_away(w: World) -> None:
    """The copy gave its obligation to the page kept; then the two swap places. The obligation stays open where it is:
    the copy's own one has ended already and cannot take it back."""
    first, second = w.pages[0], w.pages[1]
    for page in (first, second):
        await w.version(page, "ingest:1", "a")
        await w.text(page, "zzalpha")
    version = w.rows("select id from app.page_source_versions where page_id = %s", first)[0][0]
    await owe(w, first, uuid.UUID(str(version)), "processing_exception", label_key="extraction_failed")
    confirm_copy(w, first, second)
    async with w.job() as conn:
        assert await review_obligations.transfer_duplicate(conn, w.case_id, first, second) is True
    async with w.job() as conn:
        assert await review_obligations.transfer_duplicate(conn, w.case_id, second, first) is False
    assert [r[4] for r in obligations(w, first)] == ["transferred"]
    assert [r[4] for r in obligations(w, second)] == [None]


async def test_text_change_alone_transfers_nothing(w: World) -> None:
    page = w.pages[0]
    version = await w.version(page)
    await w.text(page, "zzalpha")
    await owe(w, page, version)
    await w.text(page, "zzbeta", event="ocr:2")
    assert [(r[1], r[4]) for r in obligations(w, page)] == [(version, None)]
    assert w.rows("select 1 from app.page_review_obligation_transfers where case_id = %s") == []


async def test_transferred_disposition_needs_at_least_one_transfer_row(w: World) -> None:
    page = w.pages[0]
    made = await owe(w, page, await w.version(page))
    with pytest.raises(psycopg.Error):
        async with w.job() as conn:
            await conn.execute(
                "insert into app.page_review_dispositions (obligation_id, case_id, kind)"
                " values (%s, %s, 'transferred')",
                (made, w.case_id),
            )


async def test_page_removed_disposition_without_aal2_is_refused(w: World, api_db: Database) -> None:
    page = w.pages[0]
    made = await owe(w, page, await w.version(page))
    insert = (
        "insert into app.page_review_dispositions (obligation_id, case_id, kind, by_person_id)"
        " values (%s, %s, 'page_removed', %s)"
    )
    w.seed.session(w.expert, mfa_age=None)
    with pytest.raises(psycopg.Error):
        async with api_db.request(scope_for(w.expert)) as conn:
            await conn.execute(insert, (made, w.case_id, w.expert))
    w.admin.execute(
        "update app.sessions set mfa_verified_at = now() - interval '11 minutes' where person_id = %s", (w.expert,)
    )
    with pytest.raises(psycopg.Error):
        async with api_db.request(scope_for(w.expert)) as conn:
            await conn.execute(insert, (made, w.case_id, w.expert))
    w.admin.execute("update app.sessions set mfa_verified_at = now() where person_id = %s", (w.expert,))
    async with api_db.request(scope_for(w.expert)) as conn:
        await conn.execute(insert, (made, w.case_id, w.expert))
    with pytest.raises(psycopg.Error):  # the API may not write a transfer's disposition
        async with api_db.request(scope_for(w.expert)) as conn:
            await conn.execute(
                "insert into app.page_review_dispositions (obligation_id, case_id, kind)"
                " values (%s, %s, 'transferred')",
                (await owe(w, page, await w.version(page, "ingest:2", "z"), label_key="kind"), w.case_id),
            )


async def reconcile(w: World) -> None:
    async with w.job() as conn:
        await review_reconcile.reconcile(
            conn, w.case_id, crypto=w.crypto, pack=default_library().combine(*FIXTURE.codes), event="reconcile:1"
        )


def ledger(w: World) -> list[tuple[Any, ...]]:
    return w.rows("select * from app.case_review_ledgers where case_id = %s")


async def test_reconcile_job_fills_ledger_and_is_idempotent(w: World) -> None:
    for page in w.pages:
        await w.stored_words(page, "zzalpha", "zzbeta")
    wordless = w.entry(w.pages[0], 8, 9)
    w.admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, read_failure) select id, bundle_id, 'ocr_failed'"
        " from app.pages where id = %s",
        (w.pages[1],),
    )
    await reconcile(w)
    assert w.rows("select reconciled_at, pages_reconciled from app.case_review_ledgers where case_id = %s") == [
        (None, 1)
    ], "the entries of two pages were never looked for, so what is owed for them is not known"
    w.listed(w.pages[0], w.pages[2])
    await reconcile(w)
    found = ledger(w)
    columns = w.rows(
        "select initialised_at is not null, reconciled_at is not null, pages_total, pages_versioned, pages_reconciled"
        " from app.case_review_ledgers where case_id = %s"
    )
    assert columns == [(True, True, 3, 3, 3)]
    assert len(w.rows("select 1 from app.page_source_versions where case_id = %s")) == 3
    assert len(w.rows("select 1 from app.page_text_versions where case_id = %s")) == 3
    assert w.rows(
        "select page_id, label_key, entry_id from app.page_review_obligations where case_id = %s order by label_key"
    ) == [(w.pages[0], "no_words", wordless), (w.pages[1], "ocr_failed", None)]
    before = (obligations(w, w.pages[0]), obligations(w, w.pages[1]), found)
    await reconcile(w)
    assert (obligations(w, w.pages[0]), obligations(w, w.pages[1]), ledger(w)) == before


async def test_reconcile_is_not_done_while_a_page_waits_for_words(w: World) -> None:
    await w.stored_words(w.pages[0], "zzalpha")
    w.admin.execute("update app.pages set image_path = 'zz' where id = %s", (w.pages[1],))
    await reconcile(w)
    assert w.rows("select reconciled_at from app.case_review_ledgers where case_id = %s") == [(None,)]


async def test_pre_migration_legacy_read_does_not_satisfy_a_post_migration_obligation(w: World, admin_dsn: str) -> None:
    page = w.pages[0]
    w.admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, counts_for_citing)"
        " values (%s, %s, %s, 20, true)",
        (w.case_id, page, w.expert),
    )
    w.admin.execute("select app.backfill_page_source_versions()")
    version = w.rows("select id from app.page_source_versions where page_id = %s", page)[0][0]
    made = await owe(w, page, uuid.UUID(str(version)))
    async with w.job() as conn:
        assert await review_obligations.open_on_version(conn, w.case_id, uuid.UUID(str(version))) == [made]


async def test_the_flag_is_off_by_default_and_read_nowhere_else() -> None:
    from app.core.config import focus_obligations_on

    assert focus_obligations_on({}) is False
    assert focus_obligations_on({"FOCUS_OBLIGATIONS": "true"}) is True


# A quarantine ends no obligation: the movers still carry it, so undoing the quarantine leaves it open --------------


async def open_pages(w: World) -> list[tuple[uuid.UUID, uuid.UUID]]:
    async with w.job() as conn:
        return [(o.page_id, o.source_version_id) for o in await open_obligations(conn, w.case_id)]


async def test_a_new_picture_of_a_quarantined_page_still_carries_what_is_owed(w: World) -> None:
    page = w.pages[0]
    await owe(w, page, await w.version(page))
    set_quarantine(w.admin, page)
    assert await open_pages(w) == []
    new = await w.version(page, "straighten:2", "b")
    assert await open_pages(w) == []
    set_quarantine(w.admin, page, False)
    assert await open_pages(w) == [(page, new)]


async def test_splitting_a_quarantined_page_still_carries_what_is_owed(w: World) -> None:
    parent = w.pages[0]
    await owe(w, parent, await w.version(parent))
    set_quarantine(w.admin, parent)
    assert await open_pages(w) == []
    halves = w.halves(parent, 4, 5)
    versions = [await w.version(h, "split:9", str(n)) for n, h in enumerate(halves)]
    async with w.job() as conn:
        await review_obligations.carry_to_split(conn, w.case_id, parent, halves)
    set_quarantine(w.admin, parent, False)
    assert await open_pages(w) == list(zip(halves, versions, strict=True))


async def test_a_quarantined_page_confirmed_a_copy_still_carries_what_is_owed(w: World) -> None:
    kept, copy = w.pages[0], w.pages[1]
    for page in (kept, copy):
        await w.version(page, "ingest:1", "a")
        await w.text(page, "zzalpha")
    version = uuid.UUID(str(w.rows("select id from app.page_source_versions where page_id = %s", copy)[0][0]))
    await owe(w, copy, version)
    confirm_copy(w, copy, kept)
    set_quarantine(w.admin, copy)
    assert await open_pages(w) == []
    async with w.job() as conn:
        assert await review_obligations.transfer_duplicate(conn, w.case_id, copy, kept) is True
    set_quarantine(w.admin, copy, False)
    assert [page for page, _ in await open_pages(w)] == [kept]


# A copy gave its reading to the page kept, which was then removed unread: it is the copy's again ------------------


async def copies(w: World, count: int = 2) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """The first `count` pages with the same picture and words, and their versions."""
    pages = w.pages[:count]
    versions = []
    for page in pages:
        versions.append(await w.version(page, "ingest:1", "a"))
        await w.text(page, "zzalpha")
    return pages, versions


async def give(w: World, page: uuid.UUID, kept: uuid.UUID) -> None:
    confirm_copy_again(w, page, kept)
    async with w.job() as conn:
        assert await review_obligations.transfer_duplicate(conn, w.case_id, page, kept) is True


def confirm_copy_again(w: World, page: uuid.UUID, of: uuid.UUID) -> None:
    w.admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (of, page))
    w.admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, 'confirmed' from app.pages where id = %s"
        " on conflict (page_id) do update set duplicate_status = 'confirmed'",
        (page,),
    )


def undo_copy(w: World, page: uuid.UUID) -> None:
    w.admin.execute("update app.page_analysis set duplicate_status = 'kept' where page_id = %s", (page,))
    w.admin.execute("update app.pages set duplicate_of_page_id = null where id = %s", (page,))


@pytest.mark.parametrize("undone", [False, True])
async def test_the_copy_owes_again_while_the_page_kept_is_removed_unread(w: World, undone: bool) -> None:
    (kept, copy), (kept_version, copy_version) = await copies(w)
    await owe(w, copy, copy_version, "ai_positive", label_key="zz_key")
    await give(w, copy, kept)
    if undone:
        undo_copy(w, copy)
    assert await open_pages(w) == [(kept, kept_version)]
    set_quarantine(w.admin, kept)
    assert await open_pages(w) == [(copy, copy_version)]
    assert await owe(w, copy, copy_version, "ai_positive", label_key="zz_key") is None  # its own row stays ended
    assert await open_pages(w) == [(copy, copy_version)]
    set_quarantine(w.admin, copy)
    assert await open_pages(w) == []
    set_quarantine(w.admin, copy, False)
    set_quarantine(w.admin, kept, False)
    assert await open_pages(w) == [(kept, kept_version)]


async def test_a_read_of_the_page_kept_or_of_the_copy_settles_it(w: World) -> None:
    (kept, copy), (kept_version, copy_version) = await copies(w)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    set_quarantine(w.admin, kept)
    add_read(w.admin, w.case_id, copy, w.expert, copy_version)
    assert await open_pages(w) == []


async def test_a_page_kept_that_was_read_before_it_was_removed_asks_nothing_of_the_copy(w: World) -> None:
    (kept, copy), (kept_version, copy_version) = await copies(w)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    add_read(w.admin, w.case_id, kept, w.expert, kept_version)
    set_quarantine(w.admin, kept)
    assert await open_pages(w) == []


async def test_down_a_chain_of_copies_the_nearest_page_not_removed_owes(w: World) -> None:
    (last, middle, first), (_, middle_version, first_version) = await copies(w, 3)
    await owe(w, first, first_version)
    await give(w, first, middle)
    await give(w, middle, last)
    set_quarantine(w.admin, last)
    assert await open_pages(w) == [(middle, middle_version)]
    set_quarantine(w.admin, middle)
    assert await open_pages(w) == [(first, first_version)]


async def test_a_new_picture_of_the_page_kept_before_it_is_removed(w: World) -> None:
    (kept, copy), (_, copy_version) = await copies(w)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    new = await w.version(kept, "straighten:2", "b")
    assert await open_pages(w) == [(kept, new)]
    set_quarantine(w.admin, kept)
    assert await open_pages(w) == [(copy, copy_version)]


async def test_a_new_picture_of_the_copy_before_the_page_kept_is_removed(w: World) -> None:
    (kept, copy), (_, copy_version) = await copies(w)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    undo_copy(w, copy)
    new = await w.version(copy, "straighten:2", "b")
    set_quarantine(w.admin, kept)
    assert await open_pages(w) == [(copy, new)]
    add_read(w.admin, w.case_id, copy, w.expert, new)
    assert await open_pages(w) == []


async def test_a_copy_confirmed_again_of_another_page_while_it_owes_still_owes(w: World) -> None:
    (kept, copy, other), (_, copy_version, _) = await copies(w, 3)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    set_quarantine(w.admin, kept)
    confirm_copy_again(w, copy, other)
    async with w.job() as conn:
        await review_obligations.transfer_duplicate(conn, w.case_id, copy, other)
    assert await open_pages(w) == [(copy, copy_version)]


async def test_splitting_the_copy_leaves_the_halves_to_owe_once_the_page_kept_is_removed(w: World) -> None:
    (kept, copy), (kept_version, copy_version) = await copies(w)
    await owe(w, copy, copy_version)
    await give(w, copy, kept)
    undo_copy(w, copy)
    halves = w.halves(copy, 4, 5)
    versions = [await w.version(h, "split:9", str(n)) for n, h in enumerate(halves)]
    async with w.job() as conn:
        await review_obligations.carry_to_split(conn, w.case_id, copy, halves)
    set_quarantine(w.admin, kept)
    assert await open_pages(w) == list(zip(halves, versions, strict=True))
