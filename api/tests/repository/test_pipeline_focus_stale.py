"""Slice A: an AI answer about words that changed meanwhile is `stale`, not `read` (ninth review 5)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from app.features.pipeline import focus_read_repo, focus_repo, page_versions
from app.features.pipeline.focus_read import Read
from app.features.pipeline.focus_repo import EntryRow
from tests.repository.test_pipeline_page_versions_support import World, make_world
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def w(admin: psycopg.Connection, seed: Seed, worker_dsn: str) -> World:
    return make_world(admin, seed, worker_dsn)


async def claimed(w: World, focus: uuid.UUID, job: uuid.UUID) -> tuple[focus_read_repo.Claim, list[EntryRow]]:
    async with w.job() as conn:
        rows = await focus_repo.entries_to_score(conn, w.case_id)
        claim = await focus_read_repo.claim(conn, w.case_id, focus, rows, prompt_version="zz", job_id=job)
    return claim, rows


async def store(
    w: World, focus: uuid.UUID, job: uuid.UUID, claim: focus_read_repo.Claim, rows: list[EntryRow]
) -> set[uuid.UUID]:
    reads = {r.entry_id: Read(r.entry_id, "clear", "zz_visit", ("p1w1",)) for r in rows}
    async with w.job() as conn:
        return await focus_read_repo.store_batch(
            conn,
            w.case_id,
            focus,
            rows,
            reads,
            dict.fromkeys(reads, "zz-model"),
            batch_id=claim.batch_id,
            unused=(),
            prompt_version="zz",
            job_id=job,
        )


def stored(w: World) -> list[tuple[object, ...]]:
    return w.rows(
        "select status, grade, times_asked, text_version_id from app.focus_ai_reads where case_id = %s"
        " order by entry_id"
    )


async def ready(w: World) -> tuple[uuid.UUID, uuid.UUID]:
    page = w.pages[0]
    await w.version(page)
    first = await w.text(page, "zzalpha", "zzbeta")
    w.entry(page)
    w.admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core)"
        " select id, %s, %s, 'none', 0, '[]', false from app.record_entries where page_id = %s",
        (w.case_id, focus := add_focus_version(w.admin, w.case_id, 1, w.expert), page),
    )
    return focus, first


async def test_stale_claim_stores_stale_writes_no_obligation_keeps_try_and_requeues(w: World) -> None:
    focus, first = await ready(w)
    job = uuid.uuid4()
    claim, rows = await claimed(w, focus, job)  # connection A commits the claim
    assert claim.entry_ids
    assert [(r[0], r[2], r[3]) for r in stored(w)] == [("asking", 1, first)]
    await w.text(w.pages[0], "zzalpha", "zzgamma", event="ocr:2")  # connection B reads the page again

    stale = await store(w, focus, job, claim, rows)

    assert stale == claim.entry_ids
    assert [(r[0], r[1], r[2]) for r in stored(w)] == [("stale", "clear", 0)]
    assert w.rows("select 1 from app.page_review_obligations where case_id = %s") == []
    assert w.rows("select 1 from app.entry_focus_raises where case_id = %s") == []
    async with w.job() as conn:
        assert await focus_read_repo.to_ask(conn, w.case_id, focus, uuid.uuid4()) == set(claim.entry_ids)


async def test_words_read_again_while_a_batch_is_opened_wait_for_its_claim(w: World) -> None:
    """The words sent and the version claimed are of one moment: a page being read again waits for the claim."""
    focus, first = await ready(w)
    page = w.pages[0]
    async with w.job() as conn:
        rows = await focus_repo.entries_to_score(conn, w.case_id)
        await page_versions.lock_pages(conn, [page])
        again = asyncio.create_task(w.text(page, "zzalpha", "zzgamma", event="ocr:2"))
        await asyncio.sleep(0.5)
        assert not again.done()
        await focus_read_repo.claim(conn, w.case_id, focus, rows, prompt_version="zz", job_id=uuid.uuid4())
    await again
    assert [(r[0], r[3]) for r in stored(w)] == [("asking", first)]


async def test_an_answer_about_old_words_is_not_counted_as_a_link(w: World) -> None:
    focus, _ = await ready(w)
    job = uuid.uuid4()
    claim, rows = await claimed(w, focus, job)
    await w.text(w.pages[0], "zzalpha", "zzgamma", event="ocr:2")
    await store(w, focus, job, claim, rows)
    async with w.job() as conn:
        run = await focus_read_repo.run_of(conn, w.case_id, focus, datetime.now(UTC), asked=True)
    assert (run.status, run.considered, run.raised, run.not_covered) == ("failed", 0, 0, 1)


async def test_fresh_claim_on_the_new_text_version_is_accepted(w: World) -> None:
    focus, _ = await ready(w)
    job = uuid.uuid4()
    claim, rows = await claimed(w, focus, job)
    second = await w.text(w.pages[0], "zzalpha", "zzgamma", event="ocr:2")
    await store(w, focus, job, claim, rows)

    again = uuid.uuid4()
    claim, rows = await claimed(w, focus, again)
    assert claim.entry_ids
    assert await store(w, focus, again, claim, rows) == set()
    assert [(r[0], r[1], r[3]) for r in stored(w)] == [("read", "clear", second)]
