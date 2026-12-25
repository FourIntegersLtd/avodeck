"""Slice A: what focused review counts leaves out the pages that were set aside, by the rule the reader and the report
use (`core/contracts/set_aside.py`): quarantined, replaced by a later page, or a copy the expert confirmed.

- The entries on a confirmed copy or a replaced page are still sorted, so bringing the page back gives each its pile
  with no new sort; only the counts leave them out.
- A copy that is only suggested is still counted.
- What a search could not look at is counted without them too (R10-02): a search that missed only entries on pages set
  aside looked at every entry there is to look at, so it `ran`. Bringing a page back sorts again
  (`test_pipeline_focus_sort_again.py`), and the search is then `partial` if it still cannot look at the entry.
- Which entries a search missed is remembered, so one that today's packs no longer describe says so again when a page
  it missed comes back, quarantined pages included. Where an older record names none, the search never becomes `ran`.
Pages and words are made up and carry no topic of the launch packs.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_read_repo, focus_rule_route
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    run,
    stored,
)
from tests.repository.test_pipeline_focus_rules_job import freeze as freeze_rules
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, open_case, run_numbers
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on")]
MODEL = FixedEmbedder.model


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


def copy(admin: psycopg.Connection, page: uuid.UUID, of: uuid.UUID, status: str) -> None:
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (of, page))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage, duplicate_status)"
        " select id, bundle_id, 'extract', %s from app.pages where id = %s"
        " on conflict (page_id) do update set duplicate_status = excluded.duplicate_status",
        (status, page),
    )


def replace(admin: psycopg.Connection, page: uuid.UUID, by: uuid.UUID) -> None:
    admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (by, page))


def freeze(admin: psycopg.Connection, h: Any, *routes: str) -> uuid.UUID:
    snapshot = frozen(FIXTURE, routes, topic=None, words=("zzword",))
    return add_focus_version(admin, h.case_id, 1, h.expert, snapshot)


async def bands(h: Any) -> contract.EntryBands:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return await contract.entry_bands(conn, h.case_id)


async def test_pages_set_aside_are_sorted_but_no_search_counts_them(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    kept, kept_page = await rows.entry("zzword zz", embedding_model=MODEL)
    copied, copied_page = await rows.entry("zzword zz", embedding_model=MODEL)
    replaced, replaced_page = await rows.entry("zzword zz")  # the meaning search cannot look at this one
    suggested, suggested_page = await rows.entry("zz zz", embedding_model=MODEL)
    copy(admin, copied_page, kept_page, "confirmed")
    copy(admin, suggested_page, kept_page, "suggested")
    replace(admin, replaced_page, kept_page)
    freeze(admin, h, "words", "meaning")
    await run(h)
    assert set(stored(admin, h.case_id)) == {kept, copied, replaced, suggested}, "each keeps its place"
    assert await run_numbers(h) == {"words": ("ran", 2, 1, 0), "meaning": ("ran", 2, 2, 0)}


async def test_a_search_that_missed_only_a_page_set_aside_ran_until_the_page_is_back(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    _, kept_page = await rows.entry("zz zz", embedding_model=MODEL)
    _, copied_page = await rows.entry("zz zz")  # the meaning search cannot look at this one
    copy(admin, copied_page, kept_page, "confirmed")
    freeze(admin, h, "meaning")
    await run(h)
    assert (await run_numbers(h))["meaning"] == ("ran", 1, 1, 0)
    copy(admin, copied_page, kept_page, "kept")
    await run(h)
    assert (await run_numbers(h))["meaning"] == ("partial", 1, 1, 1)


@pytest.fixture
def rules(monkeypatch: pytest.MonkeyPatch) -> Any:
    """`rules(missed)` makes the rules search fail on those entries; `rules(None)` drops it from today's packs."""
    real = focus_rule_route.RuleSearch.raises

    def set_to(missed: set[uuid.UUID] | None) -> None:
        def raises(self: Any, entry: Any) -> Any:
            if entry.entry_id in (missed or ()):
                raise RuntimeError("zz")
            return real(self, entry)

        monkeypatch.setattr(focus_rule_route.RuleSearch, "raises", raises)
        if missed is None:
            monkeypatch.setattr(focus_rule_route.RuleSearch, "from_pack", lambda *_: None)

    return set_to


async def test_a_dropped_search_that_missed_an_entry_stays_partial_when_another_page_is_set_aside(
    h: Any, admin: psycopg.Connection, seed: Seed, rules: Any
) -> None:
    rows = Rows(admin, seed, h)
    (_, kept_page), (_, copied_page), (missed, _) = [await rows.entry("zz zz") for _ in range(3)]
    freeze_rules(admin, h, "words", "rules")
    rules({missed})
    await run(h)
    assert (await run_numbers(h))["rules"] == ("partial", 2, 0, 1)
    copy(admin, copied_page, kept_page, "confirmed")
    rules(None)
    for _ in range(2):  # however often it is sorted
        await run(h)
        assert (await run_numbers(h))["rules"] == ("partial", 1, 0, 1)
    copy(admin, copied_page, kept_page, "kept")
    await run(h)
    assert (await run_numbers(h))["rules"] == ("partial", 2, 0, 1)


def quarantined(admin: psycopg.Connection, page: uuid.UUID, on: bool) -> None:
    admin.execute("update app.pages set quarantined = %s where id = %s", (on, page))


@pytest.mark.parametrize("aside", ["quarantined", "copy"])
async def test_a_dropped_search_says_again_which_entry_it_missed_when_its_page_is_back(
    h: Any, admin: psycopg.Connection, seed: Seed, rules: Any, aside: str
) -> None:
    def put(on: bool) -> None:
        if aside == "copy":
            copy(admin, missed_page, kept_page, "confirmed" if on else "kept")
        else:
            quarantined(admin, missed_page, on)

    rows = Rows(admin, seed, h)
    (_, kept_page), _, (missed, missed_page) = [await rows.entry("zz zz") for _ in range(3)]
    freeze_rules(admin, h, "words", "rules")
    rules({missed})
    await run(h)
    assert (await run_numbers(h))["rules"] == ("partial", 2, 0, 1)
    put(True)
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 2, 0, 0), "it looked at every entry that is left"
    rules(None)
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 2, 0, 0)
    put(False)
    await run(h)
    assert (await run_numbers(h))["rules"] == ("partial", 2, 0, 1), "it never looked at the entry that came back"


async def test_a_dropped_search_whose_old_record_names_no_missed_entry_never_becomes_ran(
    h: Any, admin: psycopg.Connection, seed: Seed, rules: Any
) -> None:
    rows = Rows(admin, seed, h)
    (_, kept_page), (missed, missed_page) = [await rows.entry("zz zz") for _ in range(2)]
    freeze_rules(admin, h, "words", "rules")
    rules({missed})
    await run(h)
    admin.execute("update app.focus_route_runs set missed_entry_ids = null where case_id = %s", (h.case_id,))
    copy(admin, missed_page, kept_page, "confirmed")
    rules(None)
    for _ in range(2):
        await run(h)
        status, _, _, not_covered = (await run_numbers(h))["rules"]
        assert (status, not_covered) == ("failed", 1), "which entry it missed is not known"


async def test_a_dropped_search_that_looked_at_everything_still_did_when_a_page_comes_back(
    h: Any, admin: psycopg.Connection, seed: Seed, rules: Any
) -> None:
    rows = Rows(admin, seed, h)
    (_, kept_page), (_, copied_page) = [await rows.entry("zz zz") for _ in range(2)]
    copy(admin, copied_page, kept_page, "confirmed")
    freeze_rules(admin, h, "words", "rules")
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 1, 0, 0)
    copy(admin, copied_page, kept_page, "kept")
    rules(None)
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 2, 0, 0)


async def test_the_piles_leave_out_every_page_set_aside_and_give_it_back(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    kept, kept_page = await rows.entry("zzword zz")
    copied, copied_page = await rows.entry("zzword zz")
    _, replaced_page = await rows.entry("zzword zz")
    freeze(admin, h, "words")
    await run(h)
    copy(admin, copied_page, kept_page, "confirmed")
    replace(admin, replaced_page, kept_page)
    aside = await bands(h)
    assert [r.entry_id for r in aside.rows] == [kept]
    assert aside.counts["match"] == 1
    copy(admin, copied_page, kept_page, "kept")
    assert [r.entry_id for r in (await bands(h)).rows] == [kept, copied], "back in its pile, with no new sort"


async def test_the_ai_read_does_not_count_a_page_set_aside(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    rows = Rows(admin, seed, h)
    pages = [(await rows.entry("zz zz"))[1] for _ in range(2)]
    admin.execute("update app.record_entries set event_date = '2010-02-02' where page_id = any(%s)", (pages,))
    version = freeze(admin, h, "words")
    await run(h)
    copy(admin, pages[1], pages[0], "confirmed")
    async with h.api_db.request(scope_for(h.expert)) as conn:
        started = (await (await conn.execute("select now()")).fetchone() or [None])[0]
        found = await focus_read_repo.run_of(conn, h.case_id, version, started, asked=True)
        waiting = await focus_read_repo.to_ask(conn, h.case_id, version, uuid.uuid4())
    assert (found.status, found.considered, found.not_covered) == ("failed", 0, 1), "the one that counts has no answer"
    assert len(waiting) == 2, "it is still asked about, so that it has its answer when it comes back"
