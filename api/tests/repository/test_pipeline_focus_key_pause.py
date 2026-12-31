"""Slice A: a focused-review job that lost the key service never leaves the piles at `scoring` for ever (F5, F132).

`score_focus` and `read_focus_entries` both open sealed words. When the key service does not answer they pause; the
worker carries them on when it is back, and when it stays away the job ends `failed`. A failed sort is what the screens
show and an unchanged confirm of the focus queues again; a failed AI read is one search that failed, and the piles open.
No model is called.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.core.errors import ProcessingPaused
from tests.repository.test_pipeline_focus_job import focus_on, stored  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    freeze,
    h,
    reader,
    ready,
    storage,
)
from tests.support.focus_job import run_numbers
from tests.support.jobs import open_worker, run_until_ended
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]
KINDS = ["score_focus", "read_focus_entries"]


def key_service_down(
    monkeypatch: pytest.MonkeyPatch, admin: psycopg.Connection, running: Any, kind: str, times: int
) -> list[int]:
    """The key service does not answer the first `times` runs of a job of this kind. Returns how many it refused."""
    answers, refused = running.crypto.decrypt, [0]

    async def decrypt(*args: Any, **kwargs: Any) -> bytes:
        its_turn = admin.execute(
            "select 1 from app.jobs where case_id = %s and kind = %s and status = 'running'", (running.case_id, kind)
        ).fetchone()
        if its_turn is not None and refused[0] < times:
            refused[0] += 1
            raise ProcessingPaused("key_service_unreachable")
        return bytes(await answers(*args, **kwargs))

    monkeypatch.setattr(running.crypto, "decrypt", decrypt)
    return refused


async def work_off(admin: psycopg.Connection, running: Any) -> dict[str, tuple[str, str | None]]:
    """Runs the case's jobs, and any they queue, to their end with short back-offs: the newest job of each kind."""
    async with open_worker(
        running.registry, running.worker_db, running.worker_dsn, pause_delays=(0.05, 0.05)
    ) as worker:
        while True:
            ids = running.job_ids()
            await run_until_ended(worker, admin, ids)
            if running.job_ids() == ids:
                break
    found = admin.execute(
        "select distinct on (kind) kind, status, error_code from app.jobs where case_id = %s"
        " order by kind, created_at desc",
        (running.case_id,),
    )
    return {r[0]: (r[1], r[2]) for r in found.fetchall()}


@pytest.mark.parametrize("kind", KINDS)
async def test_the_job_carries_on_by_itself_when_the_key_service_is_back(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    entry, _ = await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    refused = key_service_down(monkeypatch, admin, h, kind, times=1)
    await h.enqueue("score_focus")
    assert await work_off(admin, h) == dict.fromkeys(KINDS, ("done", None))
    assert refused == [1]
    assert await ready(h) == "ready"
    assert stored(admin, h.case_id)[entry][0] == "possible"


@pytest.mark.parametrize(("kind", "ends"), [("score_focus", "failed"), ("read_focus_entries", "ready")])
async def test_a_key_service_that_stays_away_ends_the_wait_and_a_new_sort_puts_it_right(
    h: Any,  # noqa: F811
    admin: psycopg.Connection,
    seed: Seed,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    ends: str,
) -> None:
    entry, _ = await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    with monkeypatch.context() as down:
        key_service_down(down, admin, h, kind, times=999)
        await h.enqueue("score_focus")
        assert (await work_off(admin, h))[kind] == ("failed", "key_service_unreachable")
    assert await ready(h) == ends, "never `scoring` for ever, and only the sort's own job fails the sort"
    if kind == "read_focus_entries":
        assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 1)
    await h.enqueue("score_focus")  # the next sort
    assert await work_off(admin, h) == dict.fromkeys(KINDS, ("done", None))
    assert await ready(h) == "ready"
    assert stored(admin, h.case_id)[entry][0] == "possible"
