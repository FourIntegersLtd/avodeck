"""Slice A: every search of the `score_focus` job says whether it ran, and raises are only ever added to
(decision 0048, items 2, 4 and 5).

- A meaning search that could not look is recorded as `failed` only when it never looked in this version: one that
  looked in an earlier sort of the version keeps what that sort recorded. One that could not look at every page is
  `partial`, one with nothing to look for or not in the version's routes `off`. The words' answer stands whatever
  happens to it.
- A sort that failed is never `ready`. A version that froze its routes is `ready` only once each has a run record; a
  failed search does not lock the expert out of the piles.
- A later run of one search never removes another's raises, and a failed one removes nothing.
Pages and words are made up and carry no topic of the launch packs.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_job
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    open_harness,
    run,
    snapshot,
    stored,
)
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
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
def opened(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> Any:
    """`opened(embedder=...)`: a case with focused review on and a worker to run its jobs."""
    return lambda **extra: open_harness(admin, api_db, worker_dsn, auth_env, seed, storage, **extra)


def frozen(*words: str, routes: tuple[str, ...] = ("words", "meaning"), **extra: Any) -> dict[str, Any]:
    pack = default_library().combine(*LAUNCH.codes)
    return {
        **snapshot(*words),
        "pack_versions": dict(pack.versions),
        "rule_set": contract.FOCUS_RULE_SET,
        "routes": list(routes),
        **extra,
    }


async def runs(h: Any, api_db: Database, version: int | None = None) -> dict[str, contract.RouteRun]:
    async with api_db.request(scope_for(h.expert)) as conn:
        return {r.route: r for r in await contract.route_runs(conn, h.case_id, version)}


async def raises(h: Any, api_db: Database, version: int | None = None) -> list[contract.EntryRaise]:
    async with api_db.request(scope_for(h.expert)) as conn:
        return await contract.entry_raises(conn, h.case_id, version)


async def status(h: Any, api_db: Database) -> str:
    async with api_db.request(scope_for(h.expert)) as conn:
        return await contract.scoring_status(conn, h.case_id)


def numbers(found: contract.RouteRun) -> tuple[str, int, int, int]:
    return (found.status, found.considered, found.raised, found.not_covered)


async def test_both_searches_record_that_they_ran_and_what_they_raised(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        rows = Rows(admin, seed, h)
        hit, _ = await rows.entry("chest pain then chest pain", embedding_model=MODEL)
        plain, _ = await rows.entry("Eczema review settled", embedding_model=MODEL)
        version = add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        assert await status(h, api_db) == "idle"
        await run(h)
        got = await runs(h, api_db)
        assert {k: numbers(v) for k, v in got.items()} == {"words": ("ran", 2, 1, 0), "meaning": ("ran", 2, 2, 0)}
        assert all(r.started_at <= r.finished_at for r in got.values())
        assert admin.execute(
            "select distinct pack_versions, rule_set from app.focus_route_runs where focus_version_id = %s", (version,)
        ).fetchall() == [(dict(default_library().combine(*LAUNCH.codes).versions), contract.FOCUS_RULE_SET)]
        found = await raises(h, api_db)
        assert [(r.entry_id, r.word_ids) for r in found if r.route == "words"] == [
            (hit, ("w1", "w2")),
            (hit, ("w4", "w5")),
        ]
        assert [(r.entry_id, r.reason_key, r.model_id) for r in found if r.route == "meaning"] == [
            (hit, "page_meaning", MODEL),
            (plain, "page_meaning", MODEL),
        ]
        assert await status(h, api_db) == "ready"
        kept = admin.execute(
            "select to_jsonb(r)::text from app.entry_focus_raises r where case_id = %s", (h.case_id,)
        ).fetchall()
        assert "chest" not in json.dumps(kept) and "pain" not in json.dumps(kept)


async def test_a_failed_meaning_search_is_recorded_as_failed_and_the_words_still_count(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    async with opened(embedder=FixedEmbedder(fail=True)) as h:
        rows = Rows(admin, seed, h)
        hit, _ = await rows.entry("chest pain", embedding_model=MODEL)
        await rows.entry("Eczema review settled", embedding_model=MODEL)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        with caplog.at_level(logging.INFO):
            await run(h)
        got = await runs(h, api_db)
        assert numbers(got["meaning"]) == ("failed", 0, 0, 2)
        assert numbers(got["words"]) == ("ran", 2, 1, 0)
        assert [(r.route, r.entry_id) for r in await raises(h, api_db)] == [("words", hit)]
        assert await status(h, api_db) == "ready", "a failed search is stated; it does not lock the piles"
        assert "chest" not in caplog.text and "Eczema" not in caplog.text


async def test_a_sort_that_failed_is_not_ready_and_records_no_search(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        await Rows(admin, seed, h).entry("chest pain", embedding_model=MODEL)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))

        async def broken(*_: Any, **__: Any) -> Any:
            raise RuntimeError("the key service is down")

        monkeypatch.setattr(focus_job, "_open_words", broken)
        await h.enqueue("score_focus")
        assert "done" not in set((await h.drain()).values())
        assert await status(h, api_db) != "ready"
        assert await runs(h, api_db) == {} and await raises(h, api_db) == []


async def test_a_version_is_not_ready_until_each_route_it_froze_has_a_run_record(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        await Rows(admin, seed, h).entry("chest pain", embedding_model=MODEL)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        await run(h)
        assert await status(h, api_db) == "ready"
        admin.execute("delete from app.focus_route_runs where case_id = %s and route = 'meaning'", (h.case_id,))
        assert await status(h, api_db) == "idle", "so the expert is offered the sort again"


@pytest.mark.parametrize(
    ("models", "expected"),
    [((MODEL, None), ("partial", 1, 1, 1)), ((None, "another-model"), ("failed", 0, 0, 2))],
    ids=["one-page-without", "no-page-with"],
)
async def test_pages_the_meaning_search_could_not_look_at_are_counted(
    opened: Any,
    admin: psycopg.Connection,
    api_db: Database,
    seed: Seed,
    models: tuple[str | None, ...],
    expected: tuple[str, int, int, int],
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        rows = Rows(admin, seed, h)
        for model in models:
            await rows.entry("Eczema review settled", embedding_model=model)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("zebra"))
        await run(h)
        assert numbers((await runs(h, api_db))["meaning"]) == expected


async def test_an_entry_with_no_words_is_counted_as_not_covered_by_the_words_search(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        rows = Rows(admin, seed, h)
        await rows.entry("chest pain", embedding_model=MODEL)
        _, page = await rows.entry("gone", embedding_model=MODEL)
        admin.execute("delete from app.ocr_words where page_id = %s", (page,))
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        await run(h)
        assert numbers((await runs(h, api_db))["words"]) == ("partial", 1, 1, 1)


async def test_a_route_with_nothing_to_look_for_or_not_switched_on_is_off(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        await Rows(admin, seed, h).entry("chest pain", embedding_model=MODEL)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen())
        await run(h)
        assert {k: v.status for k, v in (await runs(h, api_db)).items()} == {"words": "off", "meaning": "off"}
        add_focus_version(admin, h.case_id, 2, h.expert, frozen("chest pain", routes=("words", "codes")))
        await run(h)
        assert {k: v.status for k, v in (await runs(h, api_db)).items()} == {
            "words": "ran",
            "codes": "off",  # frozen, and no search of this job carries it out
            "meaning": "off",
        }
        assert {r.route for r in await raises(h, api_db)} == {"words"}
        assert await status(h, api_db) == "ready"
        assert {k: v.status for k, v in (await runs(h, api_db, 1)).items()} == {"words": "off", "meaning": "off"}


async def test_a_failed_meaning_search_removes_and_lowers_nothing_an_earlier_run_raised(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    embedder = FixedEmbedder()
    async with opened(embedder=embedder) as h:
        rows = Rows(admin, seed, h)
        entry, _ = await rows.entry("Eczema review settled", embedding_model=MODEL)
        version = add_focus_version(admin, h.case_id, 1, h.expert, frozen("zebra"))
        await run(h)
        before = await raises(h, api_db)
        piled = stored(admin, h.case_id, version)[entry]
        assert [r.route for r in before] == ["meaning"] and piled[0] == "possible"
        embedder.fail = True
        await run(h)
        assert await raises(h, api_db) == before
        assert stored(admin, h.case_id, version)[entry] == piled, "it stays in the pile it was raised to"
        assert numbers((await runs(h, api_db))["meaning"]) == ("ran", 1, 1, 0), "it looked at the entry before"


async def test_a_finished_search_replaces_its_own_raises_only(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    """After an entry is split its words belong to another entry, so the old citation must go (rule 2); the raises of
    the other routes stay."""
    async with opened(embedder=FixedEmbedder()) as h:
        entry, page = await Rows(admin, seed, h).entry("plain chest pain", embedding_model=MODEL)
        version = add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        await run(h)
        admin.execute(
            "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, reason_key, word_ids)"
            " values (%s, %s, %s, 'rules', 'zz_rule', '{}')",
            (entry, h.case_id, version),
        )
        assert sorted(r.route for r in await raises(h, api_db)) == ["meaning", "rules", "words"]
        admin.execute("update app.record_entries set last_n = 1 where id = %s", (entry,))
        await run(h)
        assert sorted(r.route for r in await raises(h, api_db)) == ["meaning", "rules"]


async def test_the_core_is_stored_with_its_reason_whatever_the_pile(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        rows = Rows(admin, seed, h)
        made = {
            "period": await rows.entry("chest pain"),
            "undated": await rows.entry("chest pain", confidence=0.1),
            "kind": await rows.entry("chest pain", kind="letter"),
            "none": await rows.entry("chest pain"),
        }
        days = {"period": "2021-03-01", "undated": None, "kind": "2019-01-01", "none": "2019-01-01"}
        for key, day in days.items():
            admin.execute("update app.record_entries set event_date = %s where id = %s", (day, made[key][0]))
        period: dict[str, Any] = {"period_start": "2021-01-01", "period_end": "2021-12-31"}
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain", **period))
        await run(h)
        async with api_db.request(scope_for(h.expert)) as conn:
            core = await contract.core_entries(conn, h.case_id)
        assert [(c.entry_id, c.reason) for c in core] == [
            (made[key][0], key) for key in ("period", "undated", "kind")
        ], "in page order"
        assert {v[0] for v in stored(admin, h.case_id).values()} == {"match", "unreadable"}


async def test_someone_without_access_reads_nothing(
    opened: Any, admin: psycopg.Connection, api_db: Database, seed: Seed
) -> None:
    async with opened(embedder=FixedEmbedder()) as h:
        await Rows(admin, seed, h).entry("chest pain", embedding_model=MODEL)
        add_focus_version(admin, h.case_id, 1, h.expert, frozen("chest pain"))
        await run(h)
        stranger: uuid.UUID = seed.person()
        async with api_db.request(scope_for(stranger)) as conn:
            for read in (contract.core_entries, contract.entry_raises, contract.route_runs):
                assert await read(conn, h.case_id) == []
