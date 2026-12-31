"""Slice A: entries a retry of the unread pages adds are sorted into the piles too (decision 0048).

`retry_unread_pages` queues the same `score_focus` job as every other job that adds entries, once, and only while
focused review is on for the case and its focus is confirmed. What was raised before stays raised. The model is a
stand-in; no model is ever called.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.ai.recordings import FixtureStore
from app.core.contracts import record_entries
from app.core.db import Database
from app.core.packs import default_library
from app.core.pdf import embedded_words, split_pages
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_extract import _open
from tests.repository.test_pipeline_focus_job import (
    Rows,
    choose,
    focus_on,  # noqa: F401  (fixture)
    run,
    snapshot,
    stored,
)
from tests.repository.test_pipeline_record_entries import answer_with, two_entries
from tests.repository.test_pipeline_support import text_pdf
from tests.support.ai import ScriptedBedrock, response
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on")]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
async def unread(
    tmp_path: Path,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Any]:
    """A case with one page the model could not read, and a model that would read two entries on it now."""
    document = text_pdf([["Seen on 12/03/2024", "by the nurse", "blood pressure fine"]])
    words = embedded_words(split_pages(document)[0]).words
    bedrock = ScriptedBedrock([response({"unexpected": "shape"})])
    async with await _open(
        LAUNCH,
        FixtureStore(tmp_path / "nothing-recorded"),
        bedrock,
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        seed=seed,
        storage=storage,
    ) as h:
        await h.upload(document)
        assert set((await h.drain()).values()) == {"done"}
        pack = default_library().combine(*LAUNCH.codes)
        bedrock.script = [answer_with(pack, "", words, two_entries(pack, words))]
        monkeypatch.setattr(record_entries, "registry", h.registry)  # the harness runs its own queue
        yield h


async def retry(h: Any) -> None:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        assert await record_entries.request_unread_retry(conn, h.case_id) is not None
    assert set((await h.drain()).values()) == {"done"}


def sorts(admin: psycopg.Connection, h: Any) -> int:
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'score_focus'", (h.case_id,)
    ).fetchone()
    assert row is not None
    return int(row[0])


async def test_the_entries_a_retry_adds_are_sorted_once_and_what_was_raised_stays(
    unread: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, unread)
    rows.n = 1  # after the page that was uploaded
    raised_before, _ = await rows.entry("zz zebraword zz")
    choose(admin, unread.case_id)
    add_focus_version(admin, unread.case_id, 1, unread.expert, snapshot("zebraword"))
    await run(unread)
    before = stored(admin, unread.case_id)
    assert before[raised_before][0] == "match" and sorts(admin, unread) == 1
    await retry(unread)
    after = stored(admin, unread.case_id)
    found = admin.execute(
        "select id from app.record_entries where bundle_id = (select bundle_id from app.cases where id = %s)",
        (unread.case_id,),
    )
    entries = {r[0] for r in found.fetchall()}
    assert len(entries) == 3 and set(after) == entries, "no entry is left without a pile"
    assert after[raised_before] == before[raised_before]
    assert sorts(admin, unread) == 2, "one sort for the retry"


@pytest.mark.parametrize("lacks", ["choice", "version"])
async def test_a_retry_queues_no_sort_while_focused_review_is_off_or_not_confirmed(
    unread: Any, admin: psycopg.Connection, lacks: str
) -> None:
    choose(admin, unread.case_id, lacks != "choice")
    if lacks != "version":
        add_focus_version(admin, unread.case_id, 1, unread.expert, snapshot("zebraword"))
    await retry(unread)
    assert sorts(admin, unread) == 0
