"""`core_preview` (core/contracts/focus.py, FR-17): how many entries the expert would have to read in full for a period
they have not confirmed yet. The number shown before confirming is the number the sort stores afterwards: same rule,
same packs, same pages left out. It writes nothing.
"""

from __future__ import annotations

import itertools
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus as contract
from app.core.contracts.review_obligations import open_obligations
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus as pipeline_focus
from app.features.pipeline import review_reconcile
from tests.repository.test_pipeline_focus_job import FixedEmbedder, Rows, focus_on, run  # noqa: F401  (fixture)
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, open_case
from tests.support.packs import FIXTURE, LAUNCH, Combo
from tests.support.seed import Seed
from tests.support.set_aside import SET_ASIDE, mark_page

pytestmark = pytest.mark.anyio

START, END = date(2021, 1, 5), date(2021, 6, 30)
DAY = timedelta(days=1)
DATES = (None, START - DAY, START, date(2021, 3, 1), END, END + DAY)


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture(params=[LAUNCH, FIXTURE], ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    found: Combo = request.param
    return found


@pytest.fixture
async def h(
    combo: Combo,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    focus_on: None,  # noqa: F811
) -> AsyncIterator[Any]:
    async with open_case(
        admin, api_db, worker_dsn, auth_env, seed, storage, combo, embedder=FixedEmbedder()
    ) as running:
        yield running


def always(combo: Combo) -> tuple[str, str]:
    rules = default_library().combine(*combo.codes).focus_always_show()
    return sorted(rules["entry_kinds"])[0], sorted(rules["source_types"])[0]


async def bundle(admin: psycopg.Connection, seed: Seed, h: Any, combo: Combo) -> list[uuid.UUID]:
    """One entry on each page: every date with a plain kind and source, then what the pack always shows, then pages
    set aside and one copy that is only suggested. Returns the pages."""
    rows, (kind, source), pages = Rows(admin, seed, h), always(combo), []

    async def add(when: date | None, **extra: Any) -> uuid.UUID:
        about: dict[str, Any] = {"kind": "consultation", "source_type": None, **extra}
        entry, page = await rows.entry("zz plain note", **about)
        admin.execute("update app.record_entries set event_date = %s where id = %s", (when, entry))
        pages.append(page)
        return page

    for when in DATES:
        await add(when)
    for extra in ({"kind": kind}, {"source_type": source}, {"kind": kind, "source_type": source}):
        await add(END + 400 * DAY, **extra)
        await add(START, **extra)
    for how in SET_ASIDE:
        mark_page(admin, await add(START), how, pages[0])
    mark_page(admin, await add(START), "suggested copy", pages[0])
    return pages


async def preview(h: Any, person: uuid.UUID, start: date = START, end: date = END) -> Any:
    async with h.api_db.request(scope_for(person)) as conn:
        await conn.execute("set transaction read only")  # a write of any kind fails here
        return await contract.core_preview(conn, h.case_id, start, end)


async def test_the_number_shown_before_confirming_is_the_core_stored_after(
    h: Any, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    await bundle(admin, seed, h, combo)
    shown = await preview(h, h.expert)
    assert admin.execute("select count(*) from app.focus_versions where case_id = %s", (h.case_id,)).fetchone() == (0,)
    dates = {"period_start": START.isoformat(), "period_end": END.isoformat()}
    add_focus_version(admin, h.case_id, 1, h.expert, frozen(combo, ["words"], **dates))
    await run(h)
    async with h.api_db.request(scope_for(h.expert)) as conn:
        stored = Counter(entry.reason for entry in await contract.core_entries(conn, h.case_id))
    assert stored == {"period": 7, "undated": 1, "kind": 2, "source": 1}
    expected: dict[str, int] = {"total": sum(stored.values()), **{str(reason): n for reason, n in stored.items()}}
    expected["pages_not_listed"] = 0
    assert shown.model_dump() == expected


async def test_a_wider_period_asks_for_more_and_one_that_ends_before_it_starts_is_refused(
    h: Any, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    await bundle(admin, seed, h, combo)
    assert (await preview(h, h.expert)).period == 7
    assert (await preview(h, h.expert, START - DAY, END + DAY)).period == 9
    with pytest.raises(ValueError):
        await preview(h, h.expert, END, START)


async def test_someone_who_cannot_see_the_case_gets_no_number(
    h: Any, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    await bundle(admin, seed, h, combo)
    assert await preview(h, seed.person()) is None


@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_someone_who_runs_the_team_but_has_no_part_in_the_case_gets_no_number(
    h: Any, admin: psycopg.Connection, seed: Seed, combo: Combo, role: str
) -> None:
    """They see the case (`case.view_metadata`) but not its records, so a count of nothing would be false."""
    await bundle(admin, seed, h, combo)
    row = admin.execute("select organisation_id from app.cases where id = %s", (h.case_id,)).fetchone()
    assert row is not None
    person = seed.person()
    seed.membership(row[0], person, role)
    async with h.api_db.request(scope_for(person)) as conn:
        cur = await conn.execute("select count(*) from app.cases where id = %s", (h.case_id,))
        assert await cur.fetchone() == (1,)
    assert await preview(h, person) is None


async def test_a_page_whose_entries_could_not_be_listed_is_counted_as_what_is_then_owed(
    h: Any, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    """Decision 0048: such a page is must-read too. It has no entry, so it is counted apart from `total`."""
    pages = await bundle(admin, seed, h, combo)
    document = seed.document(h.case_id)

    def page(n: int, *, failed: bool) -> uuid.UUID:
        found = seed.page(h.case_id, document, n)
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, stage, extracted_at, entries_extracted_at,"
            " entries_failed_at) select id, bundle_id, 'extract', now(), case when not %s then now() end,"
            " case when %s then now() end from app.pages where id = %s",
            (failed, failed, found),
        )
        return found

    page(101, failed=True)
    page(102, failed=True)
    page(103, failed=False)  # read, and it holds no entry
    for n, how in enumerate(SET_ASIDE, start=104):
        mark_page(admin, page(n, failed=True), how, pages[0])
    shown = await preview(h, h.expert)
    assert (shown.total, shown.pages_not_listed) == (11, 2)

    dates = {"period_start": START.isoformat(), "period_end": END.isoformat()}
    add_focus_version(admin, h.case_id, 1, h.expert, frozen(combo, ["words"], **dates))
    await run(h)
    database = Database(h.worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.job(h.case_id) as conn:
            pack = default_library().combine(*combo.codes)
            await review_reconcile.reconcile(conn, h.case_id, crypto=h.crypto, pack=pack, event="reconcile:1")
    finally:
        await database.close()
    async with h.api_db.request(scope_for(h.expert)) as conn:
        owed = await open_obligations(conn, h.case_id)
    assert {101, 102} <= {o.page_no for o in owed if o.label_key == "extraction_failed"}
    assert sum(1 for o in owed if o.origin == "core") == shown.total


async def test_a_case_with_no_entries_has_nothing_to_read(h: Any) -> None:
    nothing = {"total": 0, "period": 0, "undated": 0, "kind": 0, "source": 0, "pages_not_listed": 0}
    assert (await preview(h, h.expert)).model_dump() == nothing


def test_the_sort_and_the_preview_follow_one_rule() -> None:
    """Every mix of date, kind and source gives the same reason in the sort as in the contract's rule."""
    rules = pipeline_focus.Rules.from_pack(default_library().combine(*FIXTURE.codes))
    kind, source = always(FIXTURE)
    period = contract.FocusPeriod(start=START, end=END, source="expert")
    for when, k, s, days in itertools.product(DATES, (kind, "zz_plain"), (source, "zz_other", None), (period, None)):
        entry = pipeline_focus.Entry(uuid.uuid4(), uuid.uuid4(), k, s, 0.9, False, False, (), event_date=when)
        sorted_as = pipeline_focus.score_entry(entry, [], rules, period=days).core_reason
        ruled = contract.core_reason(
            when, k, s, days, always_kinds=rules.always_kinds, always_source_types=rules.always_source_types
        )
        assert ruled == sorted_as, (when, k, s, days)
