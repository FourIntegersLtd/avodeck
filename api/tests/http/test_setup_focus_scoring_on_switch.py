"""Screen 06: switching focused review back on brings the case's scores up to date (decision 0039, amended).

While the choice is off the reader shows page order and nothing scores new records (the bundle-finish hook is skipped
while off), yet the status can still read `ready`. So a real change from off to on, with a confirmed version, queues
the scoring through the shared queue (`queue_focus_scoring`, the one the confirm route uses) whatever the status
says: scores are rewritten when an entry is scored again. A repeat PUT (on to on), a double tap, a scoring job
already waiting or running, no confirmed version, or the choice going off queue nothing more. The change is decided
from the stored choice before the write, under a lock, so two simultaneous PUTs cannot both see "off".
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS
from tests.http.test_setup_focus_confirm import arrange
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


@pytest.fixture
def focus_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


def scoring_jobs(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> int:
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = %s", (world["case"], SCORE_FOCUS)
    ).fetchone()
    assert row is not None
    return int(row[0])


def advance(admin: psycopg.Connection, world: dict[str, uuid.UUID], *states: str) -> None:
    """The worker moves the scoring job on (the tests do not run it)."""
    for status in states:
        admin.execute(
            "update app.jobs set status = %s where case_id = %s and kind = %s", (status, world["case"], SCORE_FOCUS)
        )


async def confirmed(client: Any, admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    """A confirmed version whose scoring job has finished without writing a score."""
    arrange(admin, world)
    assert (await client.post(url(world, "focus/confirm"))).json()["scoring_queued"] is True
    advance(admin, world, "running", "done")
    assert scoring_jobs(admin, world) == 1


def score_current(admin: psycopg.Connection, seed: Any, world: dict[str, uuid.UUID]) -> None:
    """One record scored against the current version: the scores are up to date."""
    page = seed.page(world["case"], seed.document(world["case"]), 1)
    entry = add_entry(admin, world["case"], page, 1)
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " select %s, %s, id, 'match', 1.0, '[]' from app.focus_versions where case_id = %s",
        (entry, world["case"], world["case"]),
    )


async def switch(client: Any, world: dict[str, uuid.UUID], enabled: bool) -> Any:
    done = await client.put(url(world, "focus-choice"), json={"enabled": enabled})
    assert done.status_code == 200
    return done


async def test_switching_on_queues_the_scoring_even_when_the_status_reads_ready(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, seed: Any
) -> None:
    client = await client_for(world["expert"])
    await confirmed(client, admin, world)
    score_current(admin, seed, world)  # scored, so `ready`; records added while off are not
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 2  # the one confirm made, and one for the switch


async def test_a_repeat_put_while_on_queues_nothing(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    await confirmed(client, admin, world)  # on (the account default), confirmed, nothing scored: status idle
    await switch(client, world, True)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 1


async def test_switching_on_while_a_scoring_job_waits_or_runs_queues_no_second(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, seed: Any
) -> None:
    client = await client_for(world["expert"])
    arrange(admin, world)
    await client.post(url(world, "focus/confirm"))  # the job waits
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 1
    advance(admin, world, "running")
    score_current(admin, seed, world)  # running while the status reads ready
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 1
    advance(admin, world, "done")
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 2


async def test_switching_on_with_nothing_scored_queues_the_scoring_once(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    await confirmed(client, admin, world)
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 2
    row = admin.execute(
        "select status from app.jobs where case_id = %s and kind = %s order by created_at desc limit 1",
        (world["case"], SCORE_FOCUS),
    ).fetchone()
    assert row == ("queued",)


async def test_switching_on_after_a_failed_scoring_queues_it_again(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    arrange(admin, world)
    await client.post(url(world, "focus/confirm"))
    advance(admin, world, "running", "failed")
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 2


async def test_switching_on_without_a_confirmed_version_queues_no_scoring(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    await switch(client, world, False)
    await switch(client, world, True)
    assert scoring_jobs(admin, world) == 0


async def test_switching_off_queues_nothing(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    await confirmed(client, admin, world)
    await switch(client, world, False)
    assert scoring_jobs(admin, world) == 1


async def test_a_double_tap_on_the_switch_queues_one_job(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    await confirmed(client, admin, world)
    await switch(client, world, False)
    taps = await asyncio.gather(*(client.put(url(world, "focus-choice"), json={"enabled": True}) for _ in range(3)))
    assert [t.status_code for t in taps] == [200, 200, 200]
    assert scoring_jobs(admin, world) == 2  # the confirm's, and one for the switch
    await switch(client, world, True)  # and a tap after them adds nothing
    assert scoring_jobs(admin, world) == 2
