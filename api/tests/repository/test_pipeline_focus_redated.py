"""Slice A: an entry the date repair dates again after the sort is sorted again (decision 0048).

Its new date can be one the expert will read in full, or it can have no date any more: both put it among the entries
that must be read in full, and the final check asks only about what the sort stored. A repair that changes no entry's
date queues no sort, because the piles are not shown while one waits. Words are made up; the birth label is the pack's.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_focus_job import (
    focus_on,  # noqa: F401  (fixture)
    open_harness,
    run,
)
from tests.repository.test_pipeline_focus_job_changes import write_words
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen
from tests.support.packs import LAUNCH
from tests.support.seed import Seed
from tests.unit.test_pipeline_entry_dates_births import label_of, written

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on")]
BORN = dt.date(1969, 3, 14)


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
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as running:
        yield running


async def sorted_entry(
    h: Any, admin: psycopg.Connection, seed: Seed, words: list[str], date: dt.date | None
) -> uuid.UUID:
    """One entry dated `date`, sorted for a focus whose dates to read in full are the year 2022."""
    page = await write_words(h, admin, seed, [words])
    entry = add_entry(admin, h.case_id, page, 1, last=len(words), kind="zz_other")
    admin.execute(
        "update app.record_entries set event_date = %s, date_basis = %s where id = %s",
        (date, "printed" if date else None, entry),
    )
    period = {"period_start": "2022-01-01", "period_end": "2022-12-31"}
    add_focus_version(admin, h.case_id, 1, h.expert, frozen(LAUNCH, ("words",), topic=None, **period))
    await run(h)
    return entry


async def repair(h: Any) -> None:
    assert (await h.client.post(f"/v1/cases/{h.case_id}/repair-fact-dates")).status_code == 202
    assert set((await h.drain()).values()) == {"done"}


async def must_read(h: Any) -> list[tuple[uuid.UUID, str]]:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return [(c.entry_id, c.reason) for c in await contract.core_entries(conn, h.case_id)]


def sorts(admin: psycopg.Connection, h: Any) -> int:
    found = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'score_focus'", (h.case_id,)
    ).fetchone()
    return int(found[0]) if found else 0


@pytest.mark.parametrize(
    ("printed", "date", "reason"),
    [(["08-JUN-2022", "14:51"], dt.date(2022, 6, 8), "period"), (["zz", "zz"], None, "undated")],
    ids=["a-date-to-read-in-full", "no-date"],
)
async def test_an_entry_that_lost_a_birth_date_is_asked_for_when_it_must_be_read_in_full(
    h: Any, admin: psycopg.Connection, seed: Seed, printed: list[str], date: dt.date | None, reason: str
) -> None:
    pack = default_library().combine(*LAUNCH.codes)
    words = ["ZZNAME", label_of(pack), written(pack, BORN.day, BORN.month, BORN.year), *printed]
    entry = await sorted_entry(h, admin, seed, words, BORN)
    assert await must_read(h) == [], "a birth date is outside the dates to read in full"
    await repair(h)
    now = admin.execute("select event_date from app.record_entries where id = %s", (entry,)).fetchone()
    assert now == (date,)
    assert await must_read(h) == [(entry, reason)]


async def test_an_entry_that_got_its_first_date_is_sorted_again(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    entry = await sorted_entry(h, admin, seed, ["Seen", "08-JUN-2022", "zz"], None)
    before = sorts(admin, h)
    await repair(h)
    now = admin.execute("select event_date from app.record_entries where id = %s", (entry,)).fetchone()
    assert now == (dt.date(2022, 6, 8),)
    assert sorts(admin, h) == before + 1
    assert await must_read(h) == [(entry, "undated")], "it must be read already, and nothing leaves that group"


async def test_a_repair_that_changes_no_entry_queues_no_sort(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    await sorted_entry(h, admin, seed, ["zz", "zz", "zz"], None)
    before = sorts(admin, h)
    await repair(h)
    assert sorts(admin, h) == before


async def test_a_repair_of_several_pages_queues_one_sort(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    """R10-15: each page is repaired in a transaction of its own; one sort waits for them all."""
    entries = [await sorted_entry(h, admin, seed, ["Seen", "08-JUN-2022", "zz"], None)]
    document = seed.document(h.case_id)
    for n in (2, 3):
        page = await write_words(h, admin, seed, [["Seen", f"0{n}-JUN-2022", "zz"]], n=n, document=document)
        entry = add_entry(admin, h.case_id, page, 1, last=3, kind="zz_other")
        admin.execute("update app.record_entries set event_date = null, date_basis = null where id = %s", (entry,))
        entries.append(entry)
    before = sorts(admin, h)
    await repair(h)
    dated = admin.execute(
        "select count(*) from app.record_entries where id = any(%s) and event_date is not null", (entries,)
    ).fetchone()
    assert dated == (3,), "the repair dated every page's entry"
    assert sorts(admin, h) == before + 1
