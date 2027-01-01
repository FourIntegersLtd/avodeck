"""Slice A: when the review ledger can be trusted (migration 0182, ninth review 4.3), proved with jobs run by the worker
to their end, and who reads the review tables. Made-up pages."""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import psycopg
import pytest
from psycopg import sql

from app.core.config import PipelineBatchSettings
from app.core.crypto import DataKey
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.core.words_fingerprint import words_fingerprint
from app.features.pipeline import page_versions, review_reconcile, service, wiring
from tests.repository.test_pipeline_focus_job import choose, focus_on  # noqa: F401 - a fixture
from tests.repository.test_pipeline_page_versions_support import make_world
from tests.repository.test_pipeline_record_entries import add_entry
from tests.repository.test_pipeline_support import Harness, empty_answer, harness, text_pdf
from tests.support.ai import ScriptedBedrock
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

PAGES = [["Zzalpha zzbeta zzgamma one"], ["Zzdelta zzepsilon zzeta two"]]
SWEEP = "pipeline_compare_copies"
# What `core/contracts/review_obligations.ledger_state` asks (P1c): every run but the one that reconciled counts.
TRUSTED = """
select exists (
  select 1 from app.case_review_ledgers l
   where l.case_id = %(case)s and l.reconciled_at is not null and l.pages_reconciled = l.pages_total
     and not exists (
       select 1 from app.jobs j
        where j.case_id = l.case_id and j.id is distinct from l.reconciled_job_id
          and j.kind in ('process_bundle', 'process_pages', 'reprocess_case', 'retry_unread_pages',
                         'extract_entries', 'score_focus')
          and j.finished_at > l.reconciled_at))
"""


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> AsyncIterator[Harness]:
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
        bedrock=ScriptedBedrock([empty_answer(source)]),
    ) as made:
        yield made


def trusted(h: Harness) -> bool:
    row = h.admin.execute(TRUSTED, {"case": h.case_id}).fetchone()
    assert row is not None
    return bool(row[0])


def ledger(h: Harness) -> tuple[Any, ...]:
    row = h.admin.execute("select * from app.case_review_ledgers where case_id = %s", (h.case_id,)).fetchone()
    assert row is not None
    return tuple(row)


def reconciled_by(h: Harness) -> uuid.UUID | None:
    row = h.admin.execute(
        "select reconciled_job_id from app.case_review_ledgers where case_id = %s", (h.case_id,)
    ).fetchone()
    assert row is not None
    return None if row[0] is None else uuid.UUID(str(row[0]))


def written(h: Harness) -> list[int]:
    """How many versions, obligations, transfers and dispositions the case has."""
    tables = (
        "page_source_versions",
        "page_text_versions",
        "page_review_obligations",
        "page_review_obligation_transfers",
        "page_review_dispositions",
    )
    return [
        len(h.admin.execute(f"select 1 from app.{t} where case_id = %s", (h.case_id,)).fetchall())  # noqa: S608
        for t in tables
    ]


async def sweep(h: Harness) -> None:
    """One housekeeping round of the sweep that queues reconciliations."""
    async with await psycopg.AsyncConnection.connect(h.worker_dsn, autocommit=True) as conn:
        await h.registry.sweeps[SWEEP](conn)


async def read(h: Harness) -> None:
    await h.upload(text_pdf(PAGES))
    assert set((await h.drain()).values()) == {"done"}


def add_page(h: Harness) -> None:
    """A page nobody has read yet, as a run that grew the bundle leaves it."""
    seed = Seed(h.admin)
    seed.page(h.case_id, seed.document(h.case_id), 50)


# A run's own end does not count against it -----------------------------------------------------------------


async def test_a_bundle_run_to_its_end_leaves_a_ledger_that_can_be_trusted(h: Harness) -> None:
    await read(h)
    assert trusted(h)
    row = h.admin.execute(
        "select j.kind, j.finished_at > l.reconciled_at from app.case_review_ledgers l"
        " join app.jobs j on j.id = l.reconciled_job_id where l.case_id = %s",
        (h.case_id,),
    ).fetchone()
    assert row == ("process_bundle", True)


async def test_a_bundle_read_in_page_batches_leaves_a_ledger_that_can_be_trusted(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0038: child jobs read the pages and the parent, woken for its last steps, reconciles."""
    monkeypatch.setattr(wiring.current(), "batches", PipelineBatchSettings(pages=1, min_pages=2, window=2))
    await h.upload(text_pdf([*PAGES, ["Zzeta zztheta zziota three"]]))
    assert set((await h.drain()).values()) == {"done"}
    runs = h.admin.execute("select 1 from app.pipeline_runs where case_id = %s", (h.case_id,)).fetchall()
    assert len(runs) == 1
    assert trusted(h)


async def test_the_fingerprint_a_run_stores_is_the_one_of_the_words_as_they_are_stored(h: Harness) -> None:
    await read(h)
    async with h.worker_db.job(h.case_id) as conn:
        key = DataKey(plaintext=await h.crypto.key(conn, h.case_id, create=False), wrapped=b"")
        for page in h.pages():
            words = await page_versions.stored_words(conn, h.crypto, h.case_id, page["id"])
            version = await page_versions.current_text(conn, h.case_id, page["id"])
            assert words and version is not None
            same = version.words_fingerprint == bytes(words_fingerprint(key, words))
            assert same, "the run and the reconciliation must agree on a page's words"


@pytest.mark.parametrize("kind", ["process_pages", "extract_entries", "reprocess_case", "retry_unread_pages"])
async def test_a_later_run_with_nothing_new_writes_nothing_and_takes_over_the_ledger(h: Harness, kind: str) -> None:
    await read(h)
    before = written(h)
    job = await h.enqueue(kind)
    assert set((await h.drain()).values()) == {"done"}
    assert written(h) == before
    assert reconciled_by(h) == job
    assert trusted(h)


async def test_reconciling_twice_with_nothing_new_changes_nothing(h: Harness) -> None:
    await read(h)
    await h.enqueue("compare_copies")
    await h.drain()
    before = (written(h), ledger(h))
    await h.enqueue("compare_copies")
    assert set((await h.drain()).values()) == {"done"}
    assert (written(h), ledger(h)) == before


async def test_every_other_run_still_counts(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await read(h)

    async def nothing(ctx: JobContext) -> None: ...

    monkeypatch.setattr(service, "_reconcile", nothing)
    await h.enqueue("process_pages")
    assert set((await h.drain()).values()) == {"done"}
    assert not trusted(h)


# A reconciliation that fails ---------------------------------------------------------------------------------


@contextlib.contextmanager
def broken(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("zz")

    with monkeypatch.context() as m:
        m.setattr(review_reconcile, "reconcile", fail)
        yield


async def test_a_failed_reconcile_never_fails_the_run_and_the_ledger_is_not_trusted(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    with broken(monkeypatch):
        await read(h)  # the case's first run: there is no ledger row yet
    assert not trusted(h)
    await sweep(h)  # housekeeping tries again
    assert set((await h.drain()).values()) == {"done"}
    assert trusted(h)
    with broken(monkeypatch):
        await h.enqueue("process_pages")
        assert set((await h.drain()).values()) == {"done"}
    assert not trusted(h)
    await sweep(h)
    assert set((await h.drain()).values()) == {"done"}
    assert trusted(h)


@pytest.mark.parametrize("ends", ["reconcile fails", "the run fails first"])
async def test_a_job_that_reconciled_then_ran_again_and_did_not_is_not_trusted(
    h: Harness, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    """The first attempt reconciles and then fails. The next one changes the pages and does not reconcile: what the
    first attempt wrote must not speak for it."""
    await read(h)
    real_progress, real_reconcile, real_ready = JobContext.progress, review_reconcile.reconcile, service._ready
    attempts: list[uuid.UUID] = []

    async def progress(ctx: JobContext, pct: int, **more: Any) -> None:
        if pct == 100 and len(attempts) == 1:
            raise RuntimeError("zz")  # after this attempt has reconciled
        await real_progress(ctx, pct, **more)

    async def ready(ctx: JobContext, services: Any) -> None:
        attempts.append(ctx.job_id)
        if len(attempts) > 1:
            if len(attempts) == 2:
                add_page(h)
            if ends == "the run fails first":
                raise RuntimeError("zz")
        await real_ready(ctx, services)

    async def reconcile(*args: Any, **kwargs: Any) -> None:
        if len(attempts) > 1:
            raise RuntimeError("zz")
        await real_reconcile(*args, **kwargs)

    monkeypatch.setattr(JobContext, "progress", progress)
    monkeypatch.setattr(service, "_ready", ready)
    monkeypatch.setattr(review_reconcile, "reconcile", reconcile)
    job = await h.enqueue("process_pages")
    ended = (await h.drain())[job]
    assert len(attempts) > 1 and set(attempts) == {job}
    assert ended == ("done" if ends == "reconcile fails" else "failed")
    assert not trusted(h)
    monkeypatch.undo()
    await sweep(h)  # and housekeeping picks it up again
    assert "compare_copies" in {
        r[0] for r in h.admin.execute("select kind from app.jobs where case_id = %s", (h.case_id,)).fetchall()
    }
    await h.drain()
    assert not trusted(h), "the page that was added is still not read"


async def test_pages_read_but_never_searched_for_entries_are_not_reconciled(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    await read(h)

    async def fail(ctx: JobContext, services: Any) -> None:
        raise RuntimeError("zz")

    with monkeypatch.context() as m:
        m.setattr(service, "_sort", fail)
        await h.upload(text_pdf([["Zzeta zztheta zziota three"]]), filename="more.pdf", append=True)
        assert "failed" in (await h.drain()).values()
    assert not trusted(h)
    await sweep(h)  # the page has its words by now, and no entries
    await h.drain()
    assert not trusted(h)
    await h.enqueue("process_pages")
    await h.drain()
    assert trusted(h)


async def test_a_file_that_was_never_split_is_not_reconciled(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await read(h)

    async def fail(ctx: JobContext, services: Any) -> None:
        raise RuntimeError("zz")

    with monkeypatch.context() as m:
        m.setattr(service, "_split", fail)
        await h.upload(text_pdf([["Zzeta zztheta zziota three"]]), filename="more.pdf", append=True)
        assert "failed" in (await h.drain()).values()
    await sweep(h)
    await h.drain()
    assert not trusted(h), "its pages do not exist yet"


@pytest.mark.parametrize("sorted_meanwhile", [False, True])
async def test_a_run_that_is_paused_keeps_the_ledger_from_being_trusted(
    h: Harness, monkeypatch: pytest.MonkeyPatch, sorted_meanwhile: bool
) -> None:
    await read(h)

    async def pause(ctx: JobContext, services: Any) -> None:
        raise ProcessingPaused("cost_guard")  # waits for a person: it never finishes

    monkeypatch.setattr(service, "_sort", pause)
    await h.upload(text_pdf([["Zzeta zztheta zziota three"]]), filename="more.pdf", append=True)
    assert "paused" in (await h.drain()).values()
    assert not trusted(h)
    if sorted_meanwhile:
        await h.enqueue("compare_copies")
        await h.drain()
        assert not trusted(h), "a reconciliation beside a run that is not over does not speak for it"


# A focus sort ------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("focus_on")
async def test_a_focus_sort_leads_to_a_reconcile_that_writes_what_became_core(h: Harness) -> None:
    await read(h)
    page = h.pages()[0]["id"]
    entry = add_entry(h.admin, h.case_id, page, 1, last=2, event_date=dt.date(2020, 1, 2))
    choose(h.admin, h.case_id)
    period: dict[str, object] = {"period_start": "2020-01-01", "period_end": "2020-12-31"}
    add_focus_version(h.admin, h.case_id, 1, h.expert, {"issues": [], "terms": [], **period})
    await h.enqueue("score_focus")
    assert set((await h.drain()).values()) == {"done"}
    assert not trusted(h), "what is core may have changed"
    await sweep(h)
    assert set((await h.drain()).values()) == {"done"}
    assert trusted(h)
    assert h.admin.execute(
        "select page_id, label_key from app.page_review_obligations where entry_id = %s and origin = 'core'", (entry,)
    ).fetchall() == [(page, "period")]
    jobs = len(h.job_ids())
    await sweep(h)
    assert len(h.job_ids()) == jobs, "one sort leads to one reconciliation"


# Who reads the tables ----------------------------------------------------------------------------------------

TABLES = (
    "page_source_versions",
    "page_text_versions",
    "page_review_obligations",
    "page_review_obligation_transfers",
    "page_review_dispositions",
    "case_review_ledgers",
)


async def test_the_api_reads_the_rows_of_a_case_the_person_has_access_to_and_no_other(
    admin: psycopg.Connection, api_db: Database, seed: Seed, worker_dsn: str
) -> None:
    from app.features.pipeline import review_obligations
    from tests.support.packs import FIXTURE

    w = make_world(admin, seed, worker_dsn)
    page = w.pages[0]
    version = await w.version(page)
    await w.text(page, "zzalpha")
    async with w.job() as conn:
        await review_obligations.add(
            conn, case_id=w.case_id, page_id=page, source_version_id=version, origin="core", label_key="period"
        )
    await w.version(page, "straighten:2", "b")  # carries it: a transfer and a disposition
    async with w.job() as conn:
        pack = default_library().combine(*FIXTURE.codes)
        await review_reconcile.reconcile(conn, w.case_id, crypto=w.crypto, pack=pack, event="reconcile:1")
    stranger = seed.person()
    seed.org(members={stranger: "owner"})

    async def seen(person: uuid.UUID) -> dict[str, bool]:
        found = {}
        async with api_db.request(scope_for(person)) as conn:
            for table in TABLES:
                query = sql.SQL("select exists (select 1 from app.{} where case_id = %s)").format(sql.Identifier(table))
                row = await (await conn.execute(query, (w.case_id,))).fetchone()
                found[table] = bool(row and row[0])
        return found

    assert await seen(w.expert) == dict.fromkeys(TABLES, True)
    assert await seen(stranger) == dict.fromkeys(TABLES, False)
