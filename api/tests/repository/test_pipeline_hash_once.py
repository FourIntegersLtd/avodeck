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
from tests.repository.test_pipeline_support import Harness
from tests.security import test_foundation_file_lifecycle_validation as lifecycle
from tests.support.file_lifecycle_documents import text_pdf

pytestmark = pytest.mark.anyio

h = lifecycle.h  # the same harness fixtures
storage = lifecycle.storage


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

    job = await h.enqueue("process_pages")
    ctx = JobContext(h.worker_db, job, h.case_id, "process_pages", 1)
    await service.run_step(ctx, service.current(), "duplicates")
    assert len(asked) == first + 1, "a new job tries the page without a hash once"
    await service.run_step(ctx, service.current(), "duplicates")  # the same job again, as after a pause or a retry
    assert len(asked) == first + 1, "the same job asked for the failed page again"
