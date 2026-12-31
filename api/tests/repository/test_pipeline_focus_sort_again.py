"""Slice A: a decision that sets a page aside or brings one back queues the sort of the focused review again (R10-14,
decision 0048), so that how many entries each search looked at is right after it.

- Confirming or undoing a copy, setting a page aside as a copy, setting a page aside as not this person's, bringing it
  back, and putting a clearer copy in a page's place each queue one sort. While one waits, another decision adds none.
- What only suggests, or dismisses a suggestion (also with `undo`, as the screen sends it), changes no page and queues
  nothing.
- Each route writes its audit row before it queues the sort: confirming a focus takes the two locks in that order too,
  so a decision and a Confirm at the same moment never wait for each other.
- A clearer copy that is cut into pages later queues the sort in the step that replaces the page, so a job that fails
  after it leaves no page set aside without one.
- A document cannot be removed from a case: the route answers 404, so a page that was replaced by one of its pages
  stays replaced and nothing has to be sorted again.
- A case with focused review off, or with no confirmed focus, queues nothing.
Pages and words are made up.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest

from app.core import audit
from app.core.db import Database
from app.core.http import etag
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_job, service
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    choose,
    focus_on,  # noqa: F401  (fixture)
    run,
)
from tests.repository.test_pipeline_focus_set_aside import copy, freeze
from tests.repository.test_pipeline_support import text_pdf
from tests.support.auth import APP_ORIGIN, CSRF_HEADER, cookie_header
from tests.support.files import local_storage
from tests.support.focus_job import open_case, run_numbers
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on")]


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
) -> AsyncIterator[Any]:
    async with open_case(
        admin, api_db, worker_dsn, auth_env, seed, storage, FIXTURE, embedder=FixedEmbedder()
    ) as running:
        yield running


def waiting(h: Any) -> int:
    row = h.admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'score_focus' and status = 'queued'", (h.case_id,)
    ).fetchone()
    return int(row[0])


async def three_pages(h: Any, seed: Seed) -> list[uuid.UUID]:
    """Three read pages with one entry each."""
    rows = Rows(h.admin, seed, h)
    pages = [(await rows.entry("zzword zz"))[1] for _ in range(3)]
    h.admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage) select id, bundle_id, 'extract' from app.pages"
        " where id = any(%s)",
        (pages,),
    )
    h.admin.execute("update app.pages set image_path = 'zz/' || id where id = any(%s)", (pages,))
    return pages


def page_path(h: Any, page: uuid.UUID, what: str) -> str:
    return f"/v1/cases/{h.case_id}/pages/{page}/{what}"


async def review(h: Any, page: uuid.UUID, action: str, **extra: Any) -> None:
    row = h.admin.execute("select duplicate_version from app.page_analysis where page_id = %s", (page,)).fetchone()
    headers = {**extra, "if-match": etag(row[0])}
    sent = await h.client.patch(page_path(h, page, "duplicate"), json={"action": action}, headers=headers)
    assert sent.status_code == 200, sent.status_code


async def set_aside(h: Any, page: uuid.UUID, **extra: Any) -> None:
    sent = await h.client.put(page_path(h, page, "duplicate"), json={"copy_of_page_no": 1}, headers=extra)
    assert sent.status_code == 200, sent.status_code


async def quarantine(h: Any, page: uuid.UUID, **extra: Any) -> None:
    sent = await h.client.post(page_path(h, page, "quarantine"), json={"reason": "not_this_person"}, headers=extra)
    assert sent.status_code == 200, sent.status_code


async def bring_back(h: Any, page: uuid.UUID) -> httpx.Response:
    sent: httpx.Response = await h.client.delete(page_path(h, page, "quarantine"))
    assert sent.status_code == 200, sent.status_code
    return sent


def as_assistant(h: Any, seed: Seed) -> dict[str, str]:
    person = seed.person()
    seed.case_member(h.case_id, person, "assistant", added_by=h.expert)
    session = seed.session(person)
    return {"cookie": cookie_header(session), CSRF_HEADER: session.csrf, "origin": APP_ORIGIN}


async def words_looked_at(h: Any) -> tuple[str, int, int, int]:
    return (await run_numbers(h))["words"]


async def test_the_looked_at_number_is_right_after_each_decision_on_a_copy(h: Any, seed: Seed) -> None:
    kept, copied, _ = await three_pages(h, seed)
    copy(h.admin, copied, kept, "suggested")
    freeze(h.admin, h, "words")
    await run(h)
    assert await words_looked_at(h) == ("ran", 3, 3, 0)
    for action, looked_at in (("confirm", 2), ("undo", 3)):
        await review(h, copied, action)
        assert waiting(h) == 1, f"{action} queued no sort"
        await h.drain()
        assert await words_looked_at(h) == ("ran", looked_at, looked_at, 0)
    await set_aside(h, copied)
    assert waiting(h) == 1, "setting a page aside as a copy queued no sort"
    await h.drain()
    assert await words_looked_at(h) == ("ran", 2, 2, 0)


async def test_an_assistant_who_undoes_a_copy_queues_the_sort_too(h: Any, seed: Seed) -> None:
    kept, copied, _ = await three_pages(h, seed)
    copy(h.admin, copied, kept, "confirmed")
    freeze(h.admin, h, "words")
    await run(h)
    await review(h, copied, "undo", **as_assistant(h, seed))
    assert waiting(h) == 1


async def test_a_page_set_aside_at_the_sort_and_brought_back_is_counted_again(h: Any, seed: Seed) -> None:
    _, _, page = await three_pages(h, seed)
    freeze(h.admin, h, "words")
    await run(h)
    await quarantine(h, page)
    assert waiting(h) == 1, "a page set aside as not this person's is still counted"
    await h.drain()
    assert await words_looked_at(h) == ("ran", 2, 2, 0)
    await bring_back(h, page)
    assert waiting(h) == 1, "bringing the page back queued no sort"
    await h.drain()
    assert await words_looked_at(h) == ("ran", 3, 3, 0)


async def test_a_clearer_copy_in_a_page_s_place_queues_a_sort(h: Any, seed: Seed) -> None:
    _, _, old = await three_pages(h, seed)
    clearer = seed.document(h.case_id)
    seed.page(h.case_id, clearer, 4)
    freeze(h.admin, h, "words")
    await run(h)
    sent = await h.client.post(page_path(h, old, "replace"), json={"document_id": str(clearer)})
    assert sent.json()["new_page_no"] == 4
    assert waiting(h) == 1


async def test_a_document_whose_page_took_another_s_place_cannot_be_removed(h: Any, seed: Seed) -> None:
    """Removing it would bring the replaced page back (the link is emptied, migration 0038) with no sort waiting.
    If this fails because documents can be removed, `delete_document` must queue the sort after its audit row."""
    _, _, old = await three_pages(h, seed)
    clearer = seed.document(h.case_id)
    new = seed.page(h.case_id, clearer, 4)
    freeze(h.admin, h, "words")
    sent = await h.client.post(page_path(h, old, "replace"), json={"document_id": str(clearer)})
    assert sent.status_code == 200, sent.status_code
    await run(h)
    path = f"/v1/cases/{h.case_id}/documents/{clearer}"
    known = await h.client.patch(path, json={"obtained_how": "zz"})
    assert known.status_code == 200, "control: the named expert reaches the document at this address"
    assert (await h.client.delete(path)).status_code == 404
    left = h.admin.execute(
        "select (select count(*) from app.documents where id = %s), superseded_by_page_id from app.pages where id = %s",
        (clearer, old),
    ).fetchone()
    assert left == (1, new)
    assert waiting(h) == 0


async def test_several_decisions_wait_for_one_sort(h: Any, seed: Seed) -> None:
    _, second, third = await three_pages(h, seed)
    freeze(h.admin, h, "words")
    await run(h)
    await set_aside(h, second)
    await set_aside(h, third)
    await review(h, second, "undo")
    assert waiting(h) == 1


async def test_a_confirmed_copy_turned_back_into_a_suggestion_queues_a_sort(h: Any, seed: Seed) -> None:
    kept, copied, _ = await three_pages(h, seed)
    copy(h.admin, copied, kept, "confirmed")
    freeze(h.admin, h, "words")
    await run(h)
    await set_aside(h, copied, **as_assistant(h, seed))
    assert waiting(h) == 1, "a suggested copy is counted, a confirmed one is not"


async def test_a_suggestion_and_its_dismissal_queue_no_sort(h: Any, seed: Seed) -> None:
    _, second, third = await three_pages(h, seed)
    freeze(h.admin, h, "words")
    await run(h)
    assistant = as_assistant(h, seed)
    await set_aside(h, second, **assistant)
    await quarantine(h, third, **assistant)
    assert (await bring_back(h, third)).json()["status"] == "dismissed"
    assert waiting(h) == 0


async def test_undoing_a_copy_that_was_only_suggested_queues_no_sort(h: Any, seed: Seed) -> None:
    kept, copied, _ = await three_pages(h, seed)
    copy(h.admin, copied, kept, "suggested")
    freeze(h.admin, h, "words")
    await run(h)
    await review(h, copied, "undo")
    assert waiting(h) == 0, "the page was counted before and is counted after"


async def test_the_audit_row_is_written_before_the_sort_is_queued(
    h: Any, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept, copied, page = await three_pages(h, seed)
    copy(h.admin, copied, kept, "suggested")
    clearer = seed.document(h.case_id)
    seed.page(h.case_id, clearer, 4)
    freeze(h.admin, h, "words")
    steps: list[str] = []
    record, queue = audit.record, focus_job.queue_scoring_with

    async def recorded(conn: Any, **row: Any) -> None:
        steps.append(row["action"])
        await record(conn, **row)

    async def queued(conn: Any, case_id: uuid.UUID) -> None:
        steps.append("sort")
        await queue(conn, case_id)

    monkeypatch.setattr(audit, "record", recorded)
    monkeypatch.setattr(focus_job, "queue_scoring_with", queued)
    await review(h, copied, "confirm")
    await set_aside(h, copied)
    await quarantine(h, page)
    await bring_back(h, page)
    sent = await h.client.post(page_path(h, page, "replace"), json={"document_id": str(clearer)})
    assert sent.status_code == 200, sent.status_code
    after = [step for step in steps if step != "page.quarantine_suggested"]
    assert after[1::2] == ["sort"] * 5 and "sort" not in after[::2], steps


async def test_a_clearer_copy_cut_into_pages_later_queues_the_sort_even_when_the_job_then_fails(
    h: Any, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, old = await three_pages(h, seed)
    freeze(h.admin, h, "words")
    await run(h)
    clearer = await h.upload(text_pdf([["zzword zz"]]), append=True)
    sent = await h.client.post(page_path(h, old, "replace"), json={"document_id": str(clearer)})
    assert sent.json()["new_page_no"] is None and waiting(h) == 0, "nothing is replaced yet"

    async def lost(*_: Any, **__: Any) -> None:
        raise ConnectionError("zz")

    monkeypatch.setattr(service, "_pictures", lost)
    await h.drain()
    row = h.admin.execute("select superseded_by_page_id is not null from app.pages where id = %s", (old,)).fetchone()
    assert row == (True,)
    kinds = h.admin.execute(
        "select kind, status from app.jobs where case_id = %s order by created_at", (h.case_id,)
    ).fetchall()
    assert ("score_focus", "done") in kinds[1:], kinds
    assert await words_looked_at(h) == ("ran", 2, 2, 0)


@pytest.mark.parametrize("off", ["the case", "no focus"])
async def test_a_case_with_nothing_to_sort_for_queues_none(h: Any, seed: Seed, off: str) -> None:
    _, second, _ = await three_pages(h, seed)
    if off == "the case":
        freeze(h.admin, h, "words")
        choose(h.admin, h.case_id, False)
    await set_aside(h, second)
    assert waiting(h) == 0
