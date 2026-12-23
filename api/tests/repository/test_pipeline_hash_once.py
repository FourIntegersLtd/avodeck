"""A picture that could not be hashed is not tried again by the same job (a resume or a retry runs the step again).

A new job tries it once more (`test_pipeline_document_processing_picture_hash.py`), and a page hashed late is then
compared as any other: a copy is set aside, a page with another value or date is not. The decode is replaced at the
sandbox call, so what is counted is how often the pipeline asks. Synthetic pages; messages name pages only.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core import sandbox
from app.core.jobs import JobContext
from app.features.pipeline import parsing, repo, service
from tests.repository.test_pipeline_duplicates import LETTER, OTHER_DATE, OTHER_VALUE
from tests.repository.test_pipeline_support import Harness
from tests.repository.test_pipeline_support import text_pdf as typed_pdf
from tests.security import test_foundation_file_lifecycle_validation as lifecycle
from tests.support.file_lifecycle_documents import text_pdf

pytestmark = pytest.mark.anyio

h = lifecycle.h  # the same harness fixtures
storage = lifecycle.storage


def hashes(h: Harness) -> list[object]:
    rows = h.admin.execute(
        "select a.phash from app.page_analysis a join app.pages p on p.id = a.page_id"
        " where a.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        (h.case_id,),
    ).fetchall()
    return [r[0] for r in rows]


async def test_a_page_whose_hash_failed_is_left_alone_by_the_same_job_and_the_others_are_hashed(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = sandbox.run
    asked: list[bytes] = []
    failing: list[bytes] = []

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if fn is not parsing.picture_hash:
            return await real(fn, *args, **kwargs)
        asked.append(args[0])
        if not failing:
            failing.append(args[0])
        if args[0] == failing[0]:
            raise sandbox.SandboxError("crashed")
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(sandbox, "run", run)
    await lifecycle.run(h, text_pdf(2, "alpha"), "two.pdf")
    first = len(asked)
    assert first == 2, "each page is asked for once"
    assert sorted(value is None for value in hashes(h)) == [False, True], "one page hashed, the failed one not"

    job = await h.enqueue("process_pages")
    ctx = JobContext(h.worker_db, job, h.case_id, "process_pages", 1)
    await service.run_step(ctx, service.current(), "duplicates")
    assert len(asked) == first + 1, "a new job tries the page without a hash once"
    await service.run_step(ctx, service.current(), "duplicates")  # the same job again, as after a pause or a retry
    assert len(asked) == first + 1, "the same job asked for the failed page again"


async def hash_again(h: Harness) -> None:
    await h.enqueue("process_pages")
    assert set((await h.drain()).values()) == {"done"}


def copies(h: Harness) -> dict[int, int]:
    number = {p["id"]: p["bundle_page_no"] for p in h.pages()}
    return {p["bundle_page_no"]: number[p["duplicate_of_page_id"]] for p in h.pages() if p["duplicate_of_page_id"]}


async def test_pages_hashed_by_a_later_job_are_compared_then(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    real = sandbox.run

    async def crashing(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if fn is parsing.picture_hash:
            raise sandbox.SandboxError("crashed")
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(sandbox, "run", crashing)
    await lifecycle.run(h, typed_pdf([LETTER, OTHER_VALUE, LETTER, OTHER_DATE]), "letters.pdf")
    assert hashes(h) == [None] * 4 and copies(h) == {}
    monkeypatch.undo()

    await hash_again(h)
    assert None not in hashes(h)
    assert copies(h) == {3: 1}, "the copy, and no page with another value or date"


async def test_an_original_hashed_later_than_its_copy_still_has_the_copy_set_aside(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = repo.pages_to_hash

    async def all_but_the_first(conn: Any, case_id: Any) -> Any:
        return (await real(conn, case_id))[1:]  # page 1 gets no hash in this run, as after a failed one

    monkeypatch.setattr(repo, "pages_to_hash", all_but_the_first)
    await lifecycle.run(h, typed_pdf([LETTER, OTHER_VALUE, LETTER, OTHER_DATE]), "letters.pdf")
    assert [value is None for value in hashes(h)] == [True, False, False, False] and copies(h) == {}
    monkeypatch.undo()

    await hash_again(h)
    assert copies(h) == {3: 1}
