"""`core/contracts/focus.py` growth for the reader (decision 0039): the piles and the state of the scoring.

- `entry_bands(conn, case_id, version=None)`: a count for each of the five bands (zero when empty) and every scored
  entry for the version (default the current one), in page order, with its matched words as term id, page id and word
  ids. Never text. Someone who cannot see the case gets nothing.
- `scoring_status(conn, case_id)`: `none` (no confirmed focus), `idle` (confirmed, nothing queued, no scores),
  `scoring` (a job is waiting or running), `failed` (the newest job failed), `ready` (the current version has scores
  and no job is under way or failed since).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import entry_bands, scoring_status
from app.core.db import Database
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    expert, stranger = seed.person(), seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    page = seed.page(case, seed.document(case), 7)
    return {
        "case": case,
        "expert": expert,
        "stranger": stranger,
        "page": page,
        "entries": [add_entry(admin, case, page, n) for n in (1, 2, 3)],
    }


def score(
    admin: psycopg.Connection,
    w: dict[str, Any],
    version: uuid.UUID,
    entry: uuid.UUID,
    band: str,
    matched: list[dict[str, Any]] | None = None,
) -> None:
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, %s, 1, %s)",
        (entry, w["case"], version, band, json.dumps(matched or [])),
    )


async def test_the_bands_of_the_current_version_with_counts(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    old = add_focus_version(admin, world["case"], 1, world["expert"])
    new = add_focus_version(admin, world["case"], 2, world["expert"])
    term = uuid.uuid4()
    hit = {"term_id": str(term), "page_id": str(world["page"]), "word_ids": ["w1", "w2"]}
    score(admin, world, old, world["entries"][0], "none")
    score(admin, world, new, world["entries"][0], "match", [hit])
    score(admin, world, new, world["entries"][1], "none")
    async with api_db.request(scope_for(world["expert"])) as conn:
        got = await entry_bands(conn, world["case"])
        older = await entry_bands(conn, world["case"], version=1)
    assert got.version == 2
    assert got.counts == {"match": 1, "possible": 0, "always": 0, "unreadable": 0, "none": 1}
    first = got.rows[0]
    assert (first.entry_id, first.band) == (world["entries"][0], "match")
    assert [(m.term_id, m.page_id, m.word_ids) for m in first.matched] == [(term, world["page"], ("w1", "w2"))]
    assert older.version == 1 and older.counts["none"] == 1


async def test_entries_of_a_quarantined_page_are_in_no_pile(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"])
    score(admin, world, version, world["entries"][0], "none")
    held = seed.page(world["case"], seed.document(world["case"]), 8)
    hidden = add_entry(admin, world["case"], held, 1)
    score(admin, world, version, hidden, "none")
    admin.execute("update app.pages set quarantined = true where id = %s", (held,))
    async with api_db.request(scope_for(world["expert"])) as conn:
        got = await entry_bands(conn, world["case"])
    assert got.counts["none"] == 1
    assert [r.entry_id for r in got.rows] == [world["entries"][0]]


async def test_a_case_with_no_focus_or_no_access_has_no_bands(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        got = await entry_bands(conn, world["case"])
    assert got.version is None and got.rows == [] and sum(got.counts.values()) == 0
    version = add_focus_version(admin, world["case"], 1, world["expert"])
    score(admin, world, version, world["entries"][0], "match")
    async with api_db.request(scope_for(world["stranger"])) as conn:
        assert (await entry_bands(conn, world["case"])).rows == []


async def test_the_scoring_status_follows_the_job_and_the_scores(
    api_db: Database, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    async def status() -> str:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await scoring_status(conn, world["case"])

    assert await status() == "none"
    version = add_focus_version(admin, world["case"], 1, world["expert"])
    assert await status() == "idle"
    job = seed.job(world["case"], kind="score_focus")
    assert await status() == "scoring"
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    assert await status() == "scoring"
    admin.execute("update app.jobs set status = 'failed' where id = %s", (job,))
    assert await status() == "failed"
    score(admin, world, version, world["entries"][0], "none")
    assert await status() == "failed"  # scores an earlier run left do not make a failed sort ready (decision 0048)
    again = seed.job(world["case"], kind="score_focus")
    admin.execute("update app.jobs set status = 'running' where id = %s", (again,))
    assert await status() == "scoring"
    admin.execute("update app.jobs set status = 'done' where id = %s", (again,))
    assert await status() == "ready"
