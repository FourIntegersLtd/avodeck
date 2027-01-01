"""P2e, first round of review findings on page events."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ServiceBusy
from app.core.contracts import page_states
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.jobs import RESUMABLE_PAUSES, JobContext
from app.core.storage import CaseFileStorage
from app.features.pipeline import ingest, lane_extract, lanes, progressive, repo, service
from tests.repository import test_pipeline_progressive as base
from tests.repository.test_pipeline_progressive import (
    Opener,
    World,
    born_digital,
    long_page,
    scanned_pdf,
    support_scope,
    texts,
    until,
)
from tests.repository.test_pipeline_support import (
    expected,
    facts_of,
    harness,
    recorded_book,
    rekeyed_store,
    subset_document,
    subset_page_bytes,
)
from tests.support.jobs import open_worker
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
storage, world = base.storage, base.world


async def _queue_read_again(w: World, page_numbers: list[int]) -> None:
    ids = [p["id"] for p in w.h.pages() if p["bundle_page_no"] in page_numbers]
    async with w.h.api_db.request(support_scope(w.h)) as conn:
        await service.queue_pages(conn, w.h.case_id, ids)


def _job_statuses(w: World, kind: str) -> list[str]:
    rows = w.h.admin.execute(
        "select status from app.jobs where case_id = %s and kind = %s", (w.h.case_id, kind)
    ).fetchall()
    return [r[0] for r in rows]


@asynccontextmanager
async def _working(w: World) -> AsyncIterator[None]:
    async with open_worker(w.h.registry, w.h.worker_db, w.h.worker_dsn) as worker:
        task = asyncio.create_task(worker.run(concurrency=1))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _sweep_and_run(w: World, kind: str) -> None:
    """The pipeline's housekeeping sweep hands a waiting job back, and a worker runs it."""
    w.h.admin.execute("select app.pipeline_heal_runs(%s)", (sorted(RESUMABLE_PAUSES),))
    async with _working(w):
        await until(lambda: _job_statuses(w, kind) == ["done"])


# --- 1: a failed read or split opens no gate ----------------------------------------------------------


async def test_a_pause_while_reading_sends_no_page_past_the_unread_one(world: Opener) -> None:
    pages = texts(3)
    pages[3] = pages[1]  # a copy of the page that cannot be read yet
    async with world(texts=pages) as w:

        async def busy(n: int) -> None:
            if n == 1:
                await until(lambda: _has_words(w, 3))
                raise ServiceBusy()

        w.ocr.before = busy
        await w.run(scanned_pdf(3))
        assert "paused" in w.statuses.values(), w.statuses
        assert w.model.asked(3) == 0
        assert _job_statuses(w, service.PROCESS_BUNDLE) == ["paused"]
        assert w.case_state() != "ready"


def _has_words(w: World, page_no: int) -> bool:
    return any(p["text_source"] is not None for p in w.h.pages() if p["bundle_page_no"] == page_no)


# --- 2: reading pages again ---------------------------------------------------------------------------


@pytest.mark.parametrize("failed_first", [False, True])
async def test_the_case_leaves_ready_while_pages_are_read_again(world: Opener, failed_first: bool) -> None:
    async with world(texts=texts(2)) as w:
        if failed_first:
            w.ocr.fail = {2}
        await w.run(scanned_pdf(2))
        assert w.case_state() == "ready"
        w.ocr.fail = set()
        seen: list[str | None] = []

        async def note(n: int) -> None:
            seen.append(w.case_state())

        w.ocr.before = note
        await _queue_read_again(w, [2])
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert seen and "ready" not in seen
        assert w.case_state() == "ready" and w.state(2) == "checked"


# --- 3: a copy follows its original again ---------------------------------------------------------------


async def test_a_failed_copy_is_checked_when_its_original_is_retried(world: Opener) -> None:
    async with world() as w:
        w.model.unreadable = {"alpha"}
        await w.run(born_digital("alpha", "bravo", "alpha"))
        assert w.state(1) == "failed" and w.state(3) == "failed"
        w.model.unreadable = set()
        await w.h.enqueue(service.RETRY_UNREAD_PAGES)
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert {s for s, _ in w.states().values()} == {"checked"}
        assert w.case_state() == "ready"
        assert w.model.asked(3) == 0  # it follows its original: no call of its own


# --- 4: flag on stores what flag off stores, and the timing is reported ---------------------------------


def _stored(w: World) -> list[tuple[Any, ...]]:
    return w.h.admin.execute(
        "select p.bundle_page_no, f.kind, f.status, f.event_date, f.date_basis, f.word_ids, f.needs_resolution::text[]"
        " from app.facts f join app.pages p on p.id = f.page_id where f.case_id = %s order by 1, 2, 6",
        (w.h.case_id,),
    ).fetchall()


@pytest.mark.parametrize("lanes_on", [False, True])
async def test_the_flag_changes_no_stored_fact(world: Opener, lanes_on: bool) -> None:
    results = []
    for flag in (False, True):
        async with world(flag=flag, lanes=lanes_on) as w:
            await w.run(born_digital("alpha", "bravo", "charlie"))
            assert set(w.statuses.values()) == {"done"}, w.statuses
            results.append((w.facts(), _stored(w)))
    assert results[0] == results[1]
    assert results[0][0]


async def test_ready_reports_the_time_to_the_first_cut_and_the_last_checked(
    world: Opener, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=progressive.__name__)
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
    lines = [r.getMessage() for r in caplog.records if r.name == progressive.__name__]
    assert any("first_cut_ms=" in line and "last_checked_ms=" in line for line in lines), lines


# --- 6: a pause in extraction stops the reader ------------------------------------------------------------


async def test_after_extraction_pauses_only_the_pages_in_flight_are_read(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "ocr_concurrency", lambda services: 2)
    pages = {n: long_page(f"tag{n}") for n in range(1, 13)}
    async with world(texts=pages, lanes=True) as w:
        paused: list[bool] = []
        started: list[int] = []

        async def refuse(request: ModelRequest) -> None:
            paused.append(True)
            raise ProcessingPaused("cost_guard")

        async def slow(n: int) -> None:
            started.append(n)
            if n > 1:
                await until(lambda: bool(paused))
                await asyncio.sleep(1)

        w.model.before = refuse
        w.ocr.before = slow
        await w.run(scanned_pdf(12))
        assert paused and len(started) <= 3, started


# --- 7: claims on the retry path, renewed while a round runs ------------------------------------------------


async def test_a_retry_leaves_a_page_another_job_holds(world: Opener) -> None:
    async with world() as w:
        w.model.unreadable = {"bravo"}
        await w.run(born_digital("alpha", "bravo"))
        w.model.unreadable = set()
        w.h.admin.execute(
            "update app.pages set extract_job = %s, extract_claimed_at = now() where id = %s",
            (uuid.uuid4(), w.h.pages()[1]["id"]),
        )
        before = w.model.asked(2)
        await w.h.enqueue(service.RETRY_UNREAD_PAGES)
        await w.drain()
        assert w.model.asked(2) == before
        assert w.case_state() != "ready"
        w.h.admin.execute("update app.pages set extract_job = null where id = %s", (w.h.pages()[1]["id"],))
        await _sweep_and_run(w, service.RETRY_UNREAD_PAGES)
        assert w.model.asked(2) == before + 1
        assert w.case_state() == "ready" and w.state(2) == "checked"


async def test_a_long_round_renews_its_claim(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progressive, "RENEW_S", 0.1)
    async with world() as w:
        renewed: list[bool] = []

        async def age(request: ModelRequest) -> None:
            if request.task_id != "T-07b" or renewed:
                return
            await asyncio.to_thread(
                w.h.admin.execute,
                "update app.pages set extract_claimed_at = now() - interval '1 hour' where extract_job is not null",
            )
            await until(
                lambda: (
                    w.h.admin.execute(
                        "select count(*) from app.pages where extract_claimed_at > now() - interval '5 minutes'"
                        " and id = any(%s)",
                        ([p["id"] for p in w.h.pages()],),
                    ).fetchone()[0]
                    > 0
                ),
                seconds=5,
            )
            renewed.append(True)

        w.model.before = age
        await w.run(born_digital("alpha"))
        assert renewed


# --- 8: one full revision a round -----------------------------------------------------------------------


async def test_the_one_call_path_records_one_revision_a_round(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[uuid.UUID] = []
    real = page_states.record_revision

    async def counted(conn: Any, case_id: uuid.UUID) -> Any:
        calls.append(case_id)
        return await real(conn, case_id)

    monkeypatch.setattr(page_states, "record_revision", counted)
    async with world() as w:
        await w.run(born_digital("alpha", "bravo", "charlie"))
        assert {s for s, _ in w.states().values()} == {"checked"}
        assert calls == [w.h.case_id]


# --- 9: finishing is part of the page's own write ---------------------------------------------------------


async def test_a_page_that_cannot_be_finished_keeps_none_of_its_rows(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = lane_extract._Run.finish

    async def breaks(self: Any, conn: Any, page: Any) -> None:
        if page.page_no == 2:
            raise RuntimeError("synthetic")
        await real(self, conn, page)

    monkeypatch.setattr(lane_extract._Run, "finish", breaks)
    async with world(lanes=True) as w:
        await w.run(born_digital("alpha", "bravo"))
        assert [f[0] for f in w.facts()] == [1]
        assert w.state(2) != "checked"


# --- 10: words but no answer and no lane report -------------------------------------------------------------


async def test_a_page_no_reader_was_asked_about_is_never_checked(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lanes, "PICTURE_LANE", 1)  # the first reader is skipped without a call or a report
    async with world(lanes=True) as w:
        await w.run(born_digital("alpha"))
        assert w.model.asked(1) == 0
        assert w.states()[1] == ("failed", "extraction_failed")


async def test_the_api_reads_and_the_worker_writes_the_claim_columns(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha"))
        ids = [p["id"] for p in w.h.pages()]
        async with w.h.api_db.request(support_scope(w.h)) as conn:
            cur = await conn.execute("select extract_job, extract_claimed_at from app.pages where id = any(%s)", (ids,))
            assert await cur.fetchall() == [(None, None)]
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert await repo.claim_pages(conn, ids, uuid.uuid4()) == ids


async def test_the_recorded_bundle_gives_the_same_facts_with_the_flag_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,  # noqa: F811 - the fixture above
) -> None:
    """The acceptance check of P2e. A copy is the one difference by design: flag on, it is never sent to a model."""
    store = rekeyed_store(tmp_path / "recordings", subset_document(), subset_page_bytes())
    case = expected("case.json")
    results = []
    for flag in (None, "1"):
        if flag:
            monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", flag)
        else:
            monkeypatch.delenv("PIPELINE_PROGRESSIVE_READY", raising=False)
        expert = seed.person()
        case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
        async with harness(
            admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
            expert=expert, case_id=case_id, ocr_store=store, bedrock=recorded_book(store),
            names=list(case["case_names"]), dates_of_birth=[dt.date.fromisoformat(case["dob"])],
        ) as h:  # fmt: skip
            await h.upload(subset_document())
            finished = await h.drain(timeout=300)
            assert set(finished.values()) == {"done"}, finished
            copies = {p["bundle_page_no"] for p in h.pages() if p["duplicate_of_page_id"]}
            facts = sorted(
                (f["bundle_page_no"], f["kind"], f["value"], str(f["event_date"]), tuple(f["word_ids"]))
                for f in facts_of(h)
            )
            results.append((copies, facts))
    (off_copies, off), (on_copies, on) = results
    assert off_copies == on_copies
    assert on and on == [f for f in off if f[0] not in on_copies]


# --- second round 1: a page whose words arrive late is extracted ------------------------------------------


async def test_a_page_read_after_its_ocr_failed_is_sent_to_the_model(world: Opener) -> None:
    async with world(texts=texts(2)) as w:
        w.ocr.fail = {2}
        await w.run(scanned_pdf(2))
        assert w.states()[2] == ("failed", "ocr_failed") and w.model.asked(2) == 0
        w.ocr.fail = set()
        await _queue_read_again(w, [2])
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert w.model.asked(2) == 1
        assert [f[0] for f in w.facts()] == [1, 2]
        assert w.state(2) == "checked" and w.case_state() == "ready"


# --- second round 2: an undone quarantine ------------------------------------------------------------------


async def test_the_case_is_not_ready_while_an_undone_page_waits_to_be_extracted(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
        url = f"/v1/cases/{w.h.case_id}/pages/{w.h.pages()[1]['id']}/quarantine"
        answer = await w.h.client.post(url, json={"reason": "wrong_patient"})
        assert answer.status_code == 200, answer.text
        await w.drain()
        answer = await w.h.client.delete(url)
        assert answer.status_code == 200, answer.text

        async def refuse(request: ModelRequest) -> None:
            raise ProcessingPaused("cost_guard")

        w.model.before = refuse
        await w.drain()
        assert _job_statuses(w, service.PROCESS_PAGES) == ["paused"], w.statuses
        assert w.case_state() != "ready"


# --- second round 3: a redraw that fails ---------------------------------------------------------------------


async def test_a_checked_page_whose_redraw_fails_is_failed_and_the_case_is_ready(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))

        async def altered(self: Any, doc: Any) -> Any:
            raise ingest.Altered()

        monkeypatch.setattr(ingest._Files, "load", altered)
        await _queue_read_again(w, [2])
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert w.states()[2] == ("failed", "ocr_failed")
        assert w.case_state() == "ready"


async def test_a_page_never_read_whose_redraw_fails_is_failed(world: Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    async with world(texts=texts(2)) as w:

        async def busy(n: int) -> None:
            if n == 2:
                raise ServiceBusy()

        w.ocr.before = busy
        await w.run(scanned_pdf(2))
        assert w.state(2) == "cut"
        w.ocr.before = None

        async def altered(self: Any, doc: Any) -> Any:
            raise ingest.Altered()

        monkeypatch.setattr(ingest._Files, "load", altered)
        await _queue_read_again(w, [2])
        await w.drain()
        assert w.states()[2] == ("failed", "ocr_failed")
        assert w.case_state() == "ready"


# --- third round: a page moved while the case is being closed ----------------------------------------------------


async def test_a_page_sent_back_while_the_case_closes_keeps_it_from_ready(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
        w.h.admin.execute("update app.cases set processing_state = 'checking' where id = %s", (w.h.case_id,))
        page = w.h.pages()[1]["id"]
        async with w.h.worker_db.job(w.h.case_id) as conn:
            await page_states.lock_bundle_revisions(conn)
            await repo.walk(conn, {page: ("words_available", None)})
            closing = asyncio.create_task(
                progressive.close(JobContext(w.h.worker_db, uuid.uuid4(), w.h.case_id, service.PROCESS_BUNDLE, 1))
            )
            await until(lambda: _waiting_for_a_lock(w))
        await closing
        assert w.state(2) == "words_available" and w.case_state() == "checking"


def _waiting_for_a_lock(w: World) -> bool:
    row = w.h.admin.execute(
        "select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
    ).fetchone()
    return row is not None and row[0] > 0


# --- second round 5: waiting for another job's claim -----------------------------------------------------------


async def test_the_wait_for_another_jobs_claim_notices_stop(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
        page = w.h.pages()[1]["id"]
        w.h.admin.execute(
            "update app.pages set extract_job = %s, extract_claimed_at = now() where id = %s", (uuid.uuid4(), page)
        )
        await _queue_read_again(w, [2])
        async with _working(w):
            await until(lambda: w.state(2) == "words_available")
            w.h.admin.execute(
                "insert into app.case_processing (case_id, cancel_requested_at) values (%s, now())"
                " on conflict (case_id) do update set cancel_requested_at = now()",
                (w.h.case_id,),
            )
            await until(lambda: _job_statuses(w, service.PROCESS_PAGES) == ["paused"], seconds=10)
        assert w.case_state() != "ready"


# --- second round 6: the other case on the bundle --------------------------------------------------------------


def _sibling(w: World, seed: Seed, state: str) -> uuid.UUID:
    """Another case on the same bundle, at `state`."""
    org = w.h.admin.execute("select organisation_id from app.cases where id = %s", (w.h.case_id,)).fetchone()
    assert org is not None
    other = seed.case(org[0], w.h.expert, packs=LAUNCH.case_row())
    w.h.admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s), processing_state = %s"
        " where id = %s",
        (w.h.case_id, state, other),
    )
    return other


def _state_of(w: World, case_id: uuid.UUID) -> str | None:
    row = w.h.admin.execute("select processing_state from app.cases where id = %s", (case_id,)).fetchone()
    assert row is not None
    return None if row[0] is None else str(row[0])


async def test_a_sibling_case_leaves_ready_while_a_shared_page_is_read_again(world: Opener, seed: Seed) -> None:
    async with world(texts=texts(2)) as w:
        await w.run(scanned_pdf(2))
        ready, busy = _sibling(w, seed, "ready"), _sibling(w, seed, "checking")
        seen: list[tuple[str | None, str | None]] = []

        async def note(n: int) -> None:
            seen.append((_state_of(w, ready), _state_of(w, busy)))

        w.ocr.before = note
        await _queue_read_again(w, [2])
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert seen == [("extracting", "checking")]
        assert (_state_of(w, ready), _state_of(w, busy)) == ("ready", "checking")
