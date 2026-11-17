"""Slice A: the `score_focus` job reads the index date of the focus version and shows the entries around it.

The date is the version's own (`focus_index_date`, the `index_date` key of the snapshot); the entry's date is
`record_entries.event_date`; the window is the pack's `days_around_index`. An entry inside it is `always` (a match
stays a match); with no index date in the version, or an entry with no date, nothing changes. Made-up words only.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_focus_job import Rows, open_harness, run, snapshot, stored
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

INDEX = dt.date(2021, 6, 15)
DAYS = int(default_library().combine(*LAUNCH.codes).focus_always_show()["days_around_index"])


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def focus_on(admin: psycopg.Connection) -> Iterator[None]:
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values ('focus_filter', 'cell', null, true)"
        " on conflict do nothing"
    )
    try:
        yield
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


def dated(admin: psycopg.Connection, entry: object, days: int | None) -> None:
    when = None if days is None else INDEX + dt.timedelta(days=days)
    admin.execute("update app.record_entries set event_date = %s where id = %s", (when, entry))


@pytest.mark.usefixtures("focus_on")
async def test_entries_inside_the_window_are_always_shown_and_the_rest_are_scored_as_before(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        edge_before, _ = await rows.entry("Eczema review settled")
        edge_after, _ = await rows.entry("Eczema review settled")
        outside, _ = await rows.entry("Eczema review settled")
        undated, _ = await rows.entry("Eczema review settled")
        found, _ = await rows.entry("Seen with chest pain today")
        for entry, days in ((edge_before, -DAYS), (edge_after, DAYS), (outside, DAYS + 1), (undated, None), (found, 1)):
            dated(admin, entry, days)
        add_focus_version(admin, h.case_id, 1, h.expert, {**snapshot("chest pain"), "index_date": INDEX.isoformat()})
        await run(h)
        got = {k: v[0] for k, v in stored(admin, h.case_id).items()}
        assert got == {
            edge_before: "always",
            edge_after: "always",
            outside: "none",
            undated: "none",
            found: "match",
        }


@pytest.mark.usefixtures("focus_on")
async def test_a_version_with_no_index_date_shows_nothing_extra(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        entry, _ = await Rows(admin, seed, h).entry("Eczema review settled")
        dated(admin, entry, 0)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        assert stored(admin, h.case_id)[entry][0] == "none"
