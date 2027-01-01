"""Slice A, P2c: what storing the screening's answers writes (ninth review 5 and 6.5, seventh review B.3). A grade that
needs a read is an `ai_positive` obligation for its issue; a failure is never "no link" and owes the page a read."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from typing import Any

import psycopg
import pytest

from app.features.pipeline import focus_read_repo, focus_repo, page_versions
from app.features.pipeline.focus_read import IssueRead, Read
from app.features.pipeline.focus_repo import EntryRow
from tests.repository.test_pipeline_page_versions_support import World, make_world, words
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

ISSUES = (uuid.uuid4(), uuid.uuid4())
WORDS = ("p1w1", "p1w2")
CLEAR = IssueRead("clear", "zz_visit", ("p1w1",))
MAY = IssueRead("may", "zz_visit", ("p1w2",))
NONE = IssueRead("none")
CANNOT = IssueRead("cannot_assess")


@pytest.fixture
def w(admin: psycopg.Connection, seed: Seed, worker_dsn: str) -> World:
    return make_world(admin, seed, worker_dsn)


def read(entry_id: uuid.UUID, *issues: IssueRead) -> Read:
    strongest = next(i for g in ("clear", "may", "cannot_assess", "none") for i in issues if i.grade == g)
    return Read(entry_id, strongest.grade, strongest.reason_key, strongest.word_ids, issues, WORDS)


async def ready(w: World) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """A version, the entry on the first page and the words it is judged on."""
    page = w.pages[0]
    await w.version(page)
    text = await w.text(page, "zzalpha", "zzbeta")
    entry = w.entry(page)
    return score(w, 1, page), text, entry


def score(w: World, number: int, page: uuid.UUID) -> uuid.UUID:
    focus = add_focus_version(w.admin, w.case_id, number, w.expert)
    w.admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core)"
        " select id, %s, %s, 'none', 0, '[]', false from app.record_entries where page_id = %s",
        (w.case_id, focus, page),
    )
    return focus


async def claimed(w: World, focus: uuid.UUID) -> tuple[uuid.UUID, focus_read_repo.Claim, list[EntryRow]]:
    job = uuid.uuid4()
    async with w.job() as conn:
        rows = await focus_repo.entries_to_score(conn, w.case_id)
        claim = await focus_read_repo.claim(conn, w.case_id, focus, rows, prompt_version="zz", job_id=job)
    return job, claim, rows


async def store(
    w: World,
    focus: uuid.UUID,
    job: uuid.UUID,
    claim: focus_read_repo.Claim,
    rows: list[EntryRow],
    reads: Sequence[Read] = (),
    **kwargs: Any,
) -> set[uuid.UUID]:
    found = {r.entry_id: r for r in reads}
    async with w.job() as conn:
        return await focus_read_repo.store_batch(
            conn,
            w.case_id,
            focus,
            rows,
            found,
            dict.fromkeys(found, "zz-model"),
            batch_id=claim.batch_id,
            unused=kwargs.pop("unused", ()),
            prompt_version="zz",
            job_id=job,
            issue_ids=ISSUES,
            requires_read=kwargs.pop("requires_read", ("clear",)),
            **kwargs,
        )


def obligations(w: World) -> list[tuple[Any, ...]]:
    return w.rows(
        "select origin, label_key, issue_id, entry_id, entry_kind, entry_first_n, entry_last_n, text_version_id,"
        " run_id from app.page_review_obligations where case_id = %s order by origin, issue_id"
    )


async def test_a_clear_owes_the_page_a_read_for_its_issue(w: World) -> None:
    focus, text, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, [read(entry, CLEAR, MAY)])
    assert obligations(w) == [("ai_positive", "zz_visit", ISSUES[0], entry, "zz_kind", 1, 2, text, None)]
    [(status, grade, found, assessed)] = w.rows(
        "select status, grade, issue_results, assessed_word_ids from app.focus_ai_reads where case_id = %s"
    )
    assert (status, grade, assessed) == ("read", "clear", list(WORDS))
    assert found == [
        {"issue_id": str(ISSUES[0]), "grade": "clear", "reason": "zz_visit", "supporting_word_ids": ["p1w1"]},
        {"issue_id": str(ISSUES[1]), "grade": "may", "reason": "zz_visit", "supporting_word_ids": ["p1w2"]},
    ]


async def test_the_pack_says_which_grades_need_a_read(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, [read(entry, CLEAR, MAY)], requires_read=("clear", "may"))
    assert [(o[0], o[2]) for o in obligations(w)] == sorted(
        [("ai_positive", ISSUES[0]), ("ai_positive", ISSUES[1])], key=str
    )


async def test_two_workers_storing_the_same_answer_write_one_obligation(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    answer = [read(entry, CLEAR, NONE)]
    await asyncio.gather(store(w, focus, job, claim, rows, answer), store(w, focus, job, claim, rows, answer))
    assert len(obligations(w)) == 1


async def test_a_stale_claim_writes_no_result_and_no_obligation(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await w.text(w.pages[0], "zzalpha", "zzgamma", event="ocr:2")
    await store(w, focus, job, claim, rows, [read(entry, CLEAR, CANNOT)])
    assert obligations(w) == []
    assert w.rows("select status, issue_results from app.focus_ai_reads where case_id = %s") == [("stale", [])]


async def test_a_later_none_leaves_the_earlier_obligation_open(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, [read(entry, CLEAR, NONE)])
    again = score(w, 2, w.pages[0])
    job, claim, rows = await claimed(w, again)
    await store(w, again, job, claim, rows, [read(entry, NONE, NONE)])
    assert len(obligations(w)) == 1
    assert w.rows("select 1 from app.page_review_dispositions where case_id = %s") == []


async def test_what_could_not_be_assessed_is_never_no_link_and_owes_a_read(w: World) -> None:
    focus, text, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, [read(entry, NONE, CANNOT)])
    assert w.rows("select status, grade from app.focus_ai_reads where case_id = %s") == [("read", "cannot_assess")]
    assert obligations(w) == [
        ("processing_exception", "screening_cannot_assess", None, entry, "zz_kind", 1, 2, text, None)
    ]


async def test_an_entry_that_failed_twice_is_not_read_and_owes_a_read(w: World) -> None:
    focus, text, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, failed={entry})
    assert w.rows("select status, grade, times_asked from app.focus_ai_reads where case_id = %s") == [
        ("not_read", None, focus_read_repo.MOST_SORTS)
    ]
    assert obligations(w) == [("processing_exception", "screening_failed", None, entry, "zz_kind", 1, 2, text, None)]


async def test_a_request_that_was_never_sent_owes_nothing(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows, unused={entry})
    assert w.rows("select status, times_asked from app.focus_ai_reads where case_id = %s") == [("not_read", 0)]
    assert obligations(w) == []


async def test_an_entry_too_long_to_ask_about_is_not_left_to_screen(w: World) -> None:
    focus, _, entry = await ready(w)
    async with w.job() as conn:
        rows = await focus_repo.entries_to_score(conn, w.case_id)
        await focus_read_repo.store_not_eligible(
            conn, w.case_id, focus, rows[0], "too_long", prompt_version="zz", job_id=uuid.uuid4()
        )
        assert await focus_read_repo.left_to_screen(conn, w.case_id, focus, uuid.uuid4()) == set()
    assert [(o[0], o[1]) for o in obligations(w)] == [("processing_exception", "too_long")]


async def test_an_entry_a_job_died_asking_about_is_owed_a_read_once_its_tries_are_used(w: World) -> None:
    focus, text, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    await store(w, focus, job, claim, rows)
    async with w.job() as conn:
        await focus_read_repo.owe_unread(conn, w.case_id, focus, uuid.uuid4())
    assert obligations(w) == [], "a try is left"
    await claimed(w, focus)  # the second try: this job never stores an answer
    for _ in range(2):
        async with w.job() as conn:
            await focus_read_repo.owe_unread(conn, w.case_id, focus, uuid.uuid4())
    assert w.rows("select status from app.focus_ai_reads where case_id = %s") == [("asking",)]
    assert obligations(w) == [("processing_exception", "screening_failed", None, entry, "zz_kind", 1, 2, text, None)]


async def test_an_answer_stored_while_the_page_is_read_again_waits_and_is_stale(w: World) -> None:
    """The page's new words are written but not committed when the answer arrives: they must not be missed."""
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    async with w.job() as conn:
        await page_versions.new_text_version(
            conn, w.case_id, w.pages[0], "ocr:2", words("zzalpha", "zzgamma"), w.crypto
        )
        storing = asyncio.create_task(store(w, focus, job, claim, rows, [read(entry, CLEAR, NONE)]))
        await asyncio.wait({storing}, timeout=0.5)
        assert not storing.done()
    assert await storing == {entry}
    assert obligations(w) == []
    assert w.rows("select status from app.focus_ai_reads where case_id = %s") == [("stale",)]


async def test_an_entry_that_grew_too_long_after_a_stale_answer_is_not_asked_about_again(w: World) -> None:
    focus, _, entry = await ready(w)
    job, claim, rows = await claimed(w, focus)
    text = await w.text(w.pages[0], "zzalpha", "zzgamma", event="ocr:2")
    await store(w, focus, job, claim, rows, [read(entry, CLEAR, NONE)])
    async with w.job() as conn:
        await focus_read_repo.store_not_eligible(
            conn, w.case_id, focus, rows[0], "too_long", prompt_version="zz", job_id=uuid.uuid4()
        )
        assert await focus_read_repo.to_ask(conn, w.case_id, focus, uuid.uuid4()) == set()
    assert w.rows(
        "select status, not_eligible_reason, grade, word_ids, text_version_id from app.focus_ai_reads"
        " where case_id = %s"
    ) == [("not_eligible", "too_long", None, [], text)]
