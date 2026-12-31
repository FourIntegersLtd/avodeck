"""Slice A: the `score_focus` job runs the codes search when the version froze it (decision 0048, items 4 and 5).

It is `off` when the version did not freeze it, or the pack lists no code for the case's topics. An entry it could not
look at is counted, and what fails is recorded and logged by kind only. Codes and words are the fixture pack's.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_codes
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    run,
    stored,
)
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, open_case, raised, run_numbers
from tests.support.packs import FIXTURE, FIXTURE_CODED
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
def opened(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> Any:
    return lambda combo: open_case(admin, api_db, worker_dsn, auth_env, seed, storage, combo, embedder=FixedEmbedder())


async def test_a_listed_code_moves_its_entry_out_of_the_not_matched_pile(
    opened: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    async with opened(FIXTURE_CODED) as h:
        rows = Rows(admin, seed, h)
        coded, _ = await rows.entry("zz seen ZQ-1002 zz")
        plain, _ = await rows.entry("zz seen 1002 zz")
        add_focus_version(admin, h.case_id, 1, h.expert, frozen(FIXTURE_CODED, ("words", "codes")))
        await run(h)
        assert (await run_numbers(h))["codes"] == ("ran", 2, 1, 0)
        assert [(r.entry_id, r.reason_key, r.word_ids, r.term_id) for r in await raised(h, "codes")] == [
            (coded, "listed_code", ("w3",), None)
        ]
        piles = stored(admin, h.case_id)
        assert piles[coded][0] == "possible" and piles[plain][0] == "none"


async def test_it_is_off_when_not_frozen_and_when_the_pack_has_no_list(
    opened: Any, admin: psycopg.Connection, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    for combo, routes in ((FIXTURE_CODED, ("words",)), (FIXTURE, ("words", "codes"))):
        async with opened(combo) as h:
            entry, _ = await Rows(admin, seed, h).entry("ZQ-1002")
            add_focus_version(admin, h.case_id, 1, h.expert, frozen(combo, routes))
            with caplog.at_level(logging.INFO):
                await run(h)
            runs = await run_numbers(h)
            assert runs.get("codes") == (("off", 0, 0, 0) if "codes" in routes else None)
            assert await raised(h, "codes") == [] and stored(admin, h.case_id)[entry][0] == "none"
    assert "codes search not run" in caplog.text and "no code list" in caplog.text


async def test_an_entry_it_could_not_read_is_counted_and_a_failure_is_recorded(
    opened: Any,
    admin: psycopg.Connection,
    seed: Seed,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with opened(FIXTURE_CODED) as h:
        rows = Rows(admin, seed, h)
        coded, _ = await rows.entry("ZQ-1002")
        _, empty = await rows.entry("gone")
        admin.execute("delete from app.ocr_words where page_id = %s", (empty,))
        add_focus_version(admin, h.case_id, 1, h.expert, frozen(FIXTURE_CODED, ("words", "codes")))
        await run(h)
        assert (await run_numbers(h))["codes"] == ("partial", 1, 1, 1)
        before = await raised(h, "codes")

        def broken(*_: Any) -> Any:
            raise RuntimeError("ZQ-1002 on the page")

        monkeypatch.setattr(focus_codes.CodeSearch, "raises", broken)
        with caplog.at_level(logging.WARNING):
            await run(h)
        runs = await run_numbers(h)
        assert runs["codes"] == ("failed", 0, 0, 2) and runs["words"][0] == "partial"
        assert await raised(h, "codes") == before, "a failed search removes nothing"
        assert stored(admin, h.case_id)[coded][0] == "possible", "and lowers nothing"
        assert "RuntimeError" in caplog.text and "ZQ-1002" not in caplog.text
