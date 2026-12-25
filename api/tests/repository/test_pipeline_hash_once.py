"""A picture that could not be hashed is not tried again by the same job (a resume or a retry runs the step again).

A new job tries it once more (`test_pipeline_document_processing_picture_hash.py`). The decode is replaced at the
sandbox call, so what is counted is how often the pipeline asks. Nothing asserted on is patient text.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core import sandbox
from app.core.jobs import JobContext
from app.features.pipeline import parsing, service
from app.features.pipeline.wiring import current
from tests.repository.test_pipeline_support import Harness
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
    assert first == 3, "each page is asked for once, and the one that crashed once more"
    assert sorted(value is None for value in hashes(h)) == [False, True], "one page hashed, the failed one not"

    job = await h.enqueue("process_pages")
    ctx = JobContext(h.worker_db, job, h.case_id, "process_pages", 1)
    await service.run_step(ctx, current(), "duplicates")
    assert len(asked) == first + 2, "a new job tries the page without a hash, with its one more go"
    await service.run_step(ctx, current(), "duplicates")  # the same job again, as after a pause or a retry
    assert len(asked) == first + 2, "the same job asked for the failed page again"
