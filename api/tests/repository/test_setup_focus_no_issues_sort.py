"""A version confirmed with every issue taken out sorts like any other: its must-read group is found, its routes are
settled and the sort is ready, so confirming it never leaves the case waiting."""

from __future__ import annotations

from datetime import date

import psycopg
import pytest

from app.core.contracts.focus import core_entries, frozen_settings, scoring_status
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_focus_job import (  # noqa: F401  (fixtures and helpers)
    Rows,
    focus_on,
    open_harness,
    run,
    storage,
    stored,
)
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.mark.usefixtures("focus_on")
async def test_a_version_with_no_issue_sorts_to_ready(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,  # noqa: F811
) -> None:
    pack = default_library().combine(*LAUNCH.codes)
    frozen = frozen_settings(pack, date(2024, 1, 1), date(2024, 6, 30), routes=("words", "codes", "rules"))
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        undated, _ = await Rows(admin, seed, h).entry("Eczema review settled")
        add_focus_version(admin, h.case_id, 1, h.expert, {"issues": [], "terms": [], **frozen})
        await run(h)
        assert set(stored(admin, h.case_id)) == {undated}
        async with api_db.request(scope_for(h.expert)) as conn:
            assert await scoring_status(conn, h.case_id) == "ready"
            assert [e.entry_id for e in await core_entries(conn, h.case_id)] == [undated]
