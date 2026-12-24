"""Slice A: a card split after it was sorted takes no evidence with it that belongs to another piece (rule 2,
decision 0048).

The first piece keeps its entry id with fewer words. A raise whose words are no longer all within it is removed,
whichever search made it: that is the one raise a sort of the same version ever loses, because the evidence is no
longer on that entry. The entry and its new pieces are searched again, and the counts are taken again. Pages and words
are made up and carry no topic of the launch packs.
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
from app.features.pipeline import focus_job, focus_text
from tests.repository.test_pipeline_focus_job import (
    Rows,
    focus_on,  # noqa: F401  (fixture)
    open_harness,
    run,
    stored,
)
from tests.repository.test_pipeline_focus_job_changes import write_words
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, run_numbers
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on")]

THREE_DATES = [
    ["Header", "page", "one"],  # w1-3
    ["01-Mar-2019", "seen", "here"],  # w4-6
    ["08-Mar-2019", "seen", "zebra"],  # w7-9
    ["15-Mar-2019", "seen", "fine"],  # w10-12
    ["Footer", "end"],  # w13-14
]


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


def freeze(admin: psycopg.Connection, h: Any, *routes: str, words: tuple[str, ...] = ("zebra",)) -> uuid.UUID:
    return add_focus_version(admin, h.case_id, 1, h.expert, frozen(LAUNCH, routes, topic=None, words=words))


def add_raise(
    admin: psycopg.Connection, h: Any, entry: uuid.UUID, version: uuid.UUID, route: str, *word_ids: str
) -> None:
    by_model = ("zz-model", "zz-prompt") if route == "ai_read" else (None, None)
    admin.execute(
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, reason_key, word_ids,"
        " model_id, prompt_version) values (%s, %s, %s, %s, 'zz_reason', %s, %s, %s)",
        (entry, h.case_id, version, route, list(word_ids), *by_model),
    )


async def raises_of(h: Any, entry: uuid.UUID) -> list[tuple[str, tuple[str, ...]]]:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        found = await contract.entry_raises(conn, h.case_id)
    return sorted((r.route, r.word_ids) for r in found if r.entry_id == entry)


async def test_the_raises_whose_words_moved_go_with_the_words_and_every_piece_is_searched(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    page = await write_words(h, admin, seed, THREE_DATES)
    whole = add_entry(admin, h.case_id, page, 4, last=12)
    version = freeze(admin, h, "words")
    await run(h)
    for route, cited in {"codes": ("w9",), "ai_read": ("w8", "w9"), "rules": ("w6", "w7")}.items():
        add_raise(admin, h, whole, version, route, *cited)
    add_raise(admin, h, whole, version, "rules", "w5")
    assert (await run_numbers(h))["words"] == ("ran", 1, 1, 0)

    assert (await h.client.post(f"/v1/cases/{h.case_id}/repair-fact-dates")).status_code == 202
    assert set((await h.drain()).values()) == {"done"}

    pieces = admin.execute(
        "select id, first_n, last_n from app.record_entries where page_id = %s order by first_n", (page,)
    ).fetchall()
    assert [(p[0] == whole, p[1], p[2]) for p in pieces] == [(True, 4, 6), (False, 7, 9), (False, 10, 12)]
    assert await raises_of(h, whole) == [("rules", ("w5",))], "what still stands on the piece stays"
    assert await raises_of(h, pieces[1][0]) == [("words", ("w9",))], "the piece that holds the words is raised"
    piles = stored(admin, h.case_id, version)
    assert [piles[p[0]][0] for p in pieces] == ["possible", "match", "none"]
    assert (await run_numbers(h))["words"] == ("ran", 3, 1, 0)


async def test_an_entry_of_the_must_read_core_stays_in_it_when_its_card_is_split(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    page = await write_words(h, admin, seed, THREE_DATES)
    whole = add_entry(admin, h.case_id, page, 4, last=12)
    freeze(admin, h, "words")
    await run(h)
    await h.client.post(f"/v1/cases/{h.case_id}/repair-fact-dates")
    assert set((await h.drain()).values()) == {"done"}
    async with h.api_db.request(scope_for(h.expert)) as conn:
        core = await contract.core_entries(conn, h.case_id)
    assert [(c.entry_id, c.reason) for c in core] == [(whole, "undated")], "it was in the core before it got its date"


async def test_the_database_drops_them_the_moment_the_words_move_and_leaves_the_pile_to_the_sort(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    entry, page = await rows.entry("zebra and later zebra")
    other, _ = await rows.entry("zebra")
    version = freeze(admin, h, "words")
    await run(h)
    add_raise(admin, h, entry, version, "rules")
    before = stored(admin, h.case_id, version)
    admin.execute("update app.record_entries set event_date = '2019-01-01' where id = %s", (entry,))
    assert len(await raises_of(h, entry)) == 3, "a date is not a move"

    admin.execute("update app.record_entries set first_n = 2 where id = %s", (entry,))
    assert await raises_of(h, entry) == [("rules", ()), ("words", ("w4",))]
    after = stored(admin, h.case_id, version)
    assert after[entry][0] == "match" and after[entry][2] == [], "never hidden before it is searched again"
    assert after[other] == before[other] and await raises_of(h, other) == [("words", ("w1",))]


async def test_the_sort_is_queued_with_the_split_so_a_repair_that_dies_cannot_lose_it(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await write_words(h, admin, seed, THREE_DATES)
    add_entry(admin, h.case_id, page, 4, last=12)
    freeze(admin, h, "words")
    await run(h)

    async def died(*_: Any) -> None:
        """The worker stopped before the last step of the repair."""

    monkeypatch.setattr(focus_job, "queue_scoring", died)
    await h.client.post(f"/v1/cases/{h.case_id}/repair-fact-dates")
    await h.drain()
    count = "select count(*) from app.jobs where case_id = %s and kind = 'score_focus'"
    assert admin.execute(count, (h.case_id,)).fetchone() == (2,)


async def test_a_card_split_while_it_is_being_sorted_is_sorted_again_and_keeps_nothing_that_moved(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, page = await Rows(admin, seed, h).entry("plain and zebra")
    version = freeze(admin, h, "words")
    real, moved = focus_text.open_words, list[uuid.UUID]()

    async def split_meanwhile(*args: Any, **kwargs: Any) -> Any:
        words = await real(*args, **kwargs)
        if not moved:
            admin.execute("update app.record_entries set last_n = 2 where id = %s", (entry,))
            moved.append(add_entry(admin, h.case_id, page, 3, last=3))
        return words

    monkeypatch.setattr(focus_job, "_open_words", split_meanwhile)
    await run(h)
    assert await raises_of(h, entry) == []
    assert await raises_of(h, moved[0]) == [("words", ("w3",))]
    piles = stored(admin, h.case_id, version)
    assert piles[entry][0] == "none" and piles[entry][2] == [] and piles[moved[0]][0] == "match"
    assert (await run_numbers(h))["words"] == ("ran", 2, 1, 0)
