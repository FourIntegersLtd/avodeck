"""Slice A: sorting a confirmed version again only ever adds to it (decision 0048).

A version froze the packs it was confirmed under, and the pack loader holds only today's. So a sort of a version that
was sorted before never removes a raise, never lowers a pile and never takes an entry out of the must-read core,
whatever today's packs say, and a search they no longer describe keeps its record. When the packs differ from the
frozen ones the run says so. Rules and words are the fixture pack's.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.packs import PackLibrary
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus, focus_rule_route
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    run,
    stored,
)
from tests.repository.test_pipeline_focus_rules_job import freeze
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus_job import open_case, raised, run_numbers
from tests.support.packs import FIXTURE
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
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> AsyncIterator[Any]:
    async with open_case(
        admin, api_db, worker_dsn, auth_env, seed, storage, FIXTURE, embedder=FixedEmbedder()
    ) as running:
        yield running


class NextRelease:
    """Today's pack after a release: a new specialty version, with nothing on the always-shown list."""

    def __init__(self, pack: Any) -> None:
        self._pack = pack
        self.versions = {**pack.versions, "specialty": "zz-specialty@99.0.0"}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pack, name)

    def focus_always_show(self) -> dict[str, Any]:
        return {**self._pack.focus_always_show(), "entry_kinds": [], "source_types": []}


@pytest.fixture
def release(monkeypatch: pytest.MonkeyPatch) -> Any:
    real = PackLibrary.for_case

    def out() -> None:
        monkeypatch.setattr(PackLibrary, "for_case", lambda self, case: NextRelease(real(self, case)))

    return out


async def changed(h: Any) -> dict[str, bool]:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return {r.route: r.rules_changed for r in await contract.route_runs(conn, h.case_id)}


async def test_a_topic_that_lost_its_rules_takes_nothing_away_and_its_search_is_not_off(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = Rows(admin, seed, h)
    entry, _ = await rows.entry("zz took zzpill")
    await rows.entry("zz nothing here")
    freeze(admin, h, "words", "rules")
    await run(h)
    before = await raised(h, "rules")
    assert [r.entry_id for r in before] == [entry]
    assert (await run_numbers(h))["rules"] == ("ran", 2, 1, 0)

    monkeypatch.setattr(focus_rule_route.RuleSearch, "from_pack", lambda *_: None)
    added, _ = await rows.entry("zz took zzpill too")  # new pages arrive
    await run(h)
    assert await raised(h, "rules") == before
    piles = stored(admin, h.case_id)
    assert piles[entry][0] == "possible" and piles[added][0] == "none"
    assert (await run_numbers(h))["rules"] == ("partial", 2, 1, 1), "it looked at two, and not at the new one"
    await run(h)
    assert (await run_numbers(h))["rules"] == ("partial", 2, 1, 1), "however often it is sorted"


async def test_words_no_longer_found_leave_the_pile_the_raise_and_the_count_as_they_were(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zz zzunusedword")
    freeze(admin, h, "words")
    await run(h)
    before, found = stored(admin, h.case_id), await raised(h, "words")
    assert before[entry][0] == "match" and found
    monkeypatch.setattr(focus, "_by_words", lambda *_: ((), ()))
    await run(h)
    assert stored(admin, h.case_id) == before and await raised(h, "words") == found
    assert (await run_numbers(h))["words"] == ("ran", 1, 1, 0)


async def test_a_shorter_always_shown_list_takes_no_entry_out_of_the_core_or_its_pile(
    h: Any, admin: psycopg.Connection, seed: Seed, release: Any
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zz nothing here", kind="zz_message")
    admin.execute("update app.record_entries set event_date = '2019-01-01' where id = %s", (entry,))
    freeze(admin, h, "words")
    await run(h)
    assert stored(admin, h.case_id)[entry][0] == "always"
    release()
    await run(h)
    async with h.api_db.request(scope_for(h.expert)) as conn:
        core = await contract.core_entries(conn, h.case_id)
    assert [(c.entry_id, c.reason) for c in core] == [(entry, "kind")]
    assert stored(admin, h.case_id)[entry][0] == "always"


async def test_the_run_says_that_the_rules_changed_since_the_focus_was_confirmed(
    h: Any, admin: psycopg.Connection, seed: Seed, release: Any
) -> None:
    await Rows(admin, seed, h).entry("zz took zzpill")
    freeze(admin, h, "words", "rules")
    await run(h)
    assert set((await changed(h)).values()) == {False}
    release()
    await run(h)
    assert set((await changed(h)).values()) == {True}


async def test_a_page_too_faint_under_the_frozen_rules_is_not_readable_because_a_release_says_so(
    h: Any, admin: psycopg.Connection, seed: Seed, release: Any
) -> None:
    faint, _ = await Rows(admin, seed, h).entry("zz nothing here", confidence=0.3)
    freeze(admin, h, "words")
    await run(h)
    assert stored(admin, h.case_id)[faint][0] == "unreadable"
    release()
    admin.execute(
        "update app.pages set ocr_confidence = 0.9 where bundle_id = (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )
    await run(h)
    assert stored(admin, h.case_id)[faint][0] == "unreadable", "the packs changed, so nothing is lowered"
