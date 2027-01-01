"""Slice A, P2b: the run of a job that failed for good says its entries are no longer being asked about.
The model is a stand-in that answers from made-up words."""

# ruff: noqa: F811  (the imported fixtures are the tests' arguments)

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.features.pipeline import focus_read_repo
from tests.repository.test_pipeline_focus_job import focus_on  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    ai_read_on,
    freeze,
    h,
    jobs_of,
    storage,
)
from tests.repository.test_pipeline_focus_read_overlap import (  # noqa: F401  (fixture)
    Held,
    named_entries,
    reader,
    sorted_beside,
    two_at_a_time,
    until,
)
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]


async def test_a_job_that_failed_for_good_lets_its_entries_go_and_the_next_one_goes_on_with_the_run(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Held, monkeypatch: pytest.MonkeyPatch
) -> None:
    await named_entries(Dated(admin, seed, h), "a")
    freeze(admin, h)
    keep, calls = focus_read_repo.store_batch, 0

    async def dies_first(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("zz")
        return await keep(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "store_batch", dies_first)
    async with two_at_a_time(h, max_attempts=1):
        await sorted_beside(h, admin, reader)
        reader.gate.set()
        await until(lambda: jobs_of(admin, h) == ["failed", "done"], "no second read followed")
    told = admin.execute(
        "select e.state from app.focus_run_events e join app.jobs j on j.id = e.job_id"
        " where e.case_id = %s and e.kind = 'entry_state' order by e.seq",
        (h.case_id,),
    ).fetchall()
    assert [row[0] for row in told] == ["waiting", "asking", "not_read", "asking", "read"]
    made = admin.execute("select count(*) from app.focus_runs where case_id = %s", (h.case_id,)).fetchone()
    assert made == (1,)
