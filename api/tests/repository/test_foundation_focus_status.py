"""`scoring_status` follows the newest run of the sort, and spot checks of every version are kept (decision 0048).

A sort that is waiting, running or failed never reads as ready, even when an earlier run left scores for the version.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    expert, outsider = seed.person(), seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    page = seed.page(case, seed.document(case), 1)
    return {
        "expert": expert,
        "outsider": outsider,
        "case": case,
        "entries": [add_entry(admin, case, page, n) for n in (1, 2, 3)],
    }


def score(admin: psycopg.Connection, world: dict[str, Any], version: uuid.UUID) -> None:
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, 'none', 0, '[]')",
        (world["entries"][0], world["case"], version),
    )


def sort_job(admin: psycopg.Connection, seed: Seed, world: dict[str, Any], *path: str, age: int = 0) -> uuid.UUID:
    """A scoring job made `age` minutes ago that went through `path`."""
    job = seed.job(world["case"], kind=focus.SCORE_FOCUS)
    admin.execute("update app.jobs set created_at = now() - make_interval(mins => %s) where id = %s", (age, job))
    for status in path:
        admin.execute("update app.jobs set status = %s where id = %s", (status, job))
    return job


async def status(api_db: Database, world: dict[str, Any], who: str = "expert") -> str:
    async with api_db.request(scope_for(world[who])) as conn:
        return await focus.scoring_status(conn, world["case"])


@pytest.mark.parametrize("path", [(), ("running",), ("running", "paused")], ids=["queued", "running", "paused"])
async def test_a_second_sort_under_way_is_not_ready(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any], path: tuple[str, ...]
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world, "running", "done", age=10)
    assert await status(api_db, world) == "ready"
    sort_job(admin, seed, world, *path)
    assert await status(api_db, world) == "scoring"


async def test_a_second_sort_that_failed_is_failed_until_one_finishes(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world, "running", "done", age=10)
    sort_job(admin, seed, world, "running", "failed", age=5)
    assert await status(api_db, world) == "failed"
    sort_job(admin, seed, world, "running", "done")
    assert await status(api_db, world) == "ready"


async def test_an_older_sort_still_running_is_not_ready(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world, "running", age=10)
    sort_job(admin, seed, world, "running", "done")
    assert await status(api_db, world) == "scoring"


async def test_a_finished_sort_of_an_earlier_version_does_not_make_a_new_one_ready(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    sort_job(admin, seed, world, "running", "done")
    add_focus_version(admin, world["case"], 2, world["expert"])
    assert await status(api_db, world) == "idle"


async def test_a_job_of_another_kind_changes_nothing_and_scores_with_no_job_kept_are_ready(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]))
    seed.job(world["case"], kind="process_bundle")
    assert await status(api_db, world) == "ready"
    assert await status(api_db, world, "outsider") == "none"


# --- spot checks of every version --------------------------------------------------------------------------------


def spot_check(
    admin: psycopg.Connection, world: dict[str, Any], version: uuid.UUID, answers: list[str], drawn: int
) -> None:
    entries = world["entries"][:drawn]
    admin.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, answers, created_by)"
        " values (%s, %s, 1, %s, %s, %s)",
        (
            world["case"],
            version,
            entries,
            json.dumps({str(e): a for e, a in zip(entries, answers, strict=False)}),
            world["expert"],
        ),
    )


async def test_a_find_in_an_earlier_version_is_not_replaced_by_a_clean_sample(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    versions = [add_focus_version(admin, world["case"], n, world["expert"]) for n in (1, 2, 3, 4)]
    spot_check(admin, world, versions[0], ["relevant", "not_relevant"], 2)
    spot_check(admin, world, versions[2], ["not_relevant"], 3)
    spot_check(admin, world, versions[3], ["not_relevant", "not_relevant"], 2)
    async with api_db.request(scope_for(world["expert"])) as conn:
        history = await focus.spot_check_history(conn, world["case"])
        current = await focus.spot_check_outcome(conn, world["case"])
    # version 2 had no check: it is not in the list
    assert [(h.version, h.done, h.drawn, h.relevant, h.not_relevant) for h in history] == [
        (1, True, 2, 1, 1),
        (3, False, 3, 0, 1),
        (4, True, 2, 0, 2),
    ]
    assert [h.focus_version_id for h in history] == [versions[0], versions[2], versions[3]]
    assert (current.done, current.drawn, current.relevant) == (True, 2, 0)


async def test_no_checks_or_no_access_gives_an_empty_history(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.spot_check_history(conn, world["case"]) == []
    spot_check(admin, world, add_focus_version(admin, world["case"], 1, world["expert"]), [], 0)
    async with api_db.request(scope_for(world["outsider"])) as conn:
        assert await focus.spot_check_history(conn, world["case"]) == []
