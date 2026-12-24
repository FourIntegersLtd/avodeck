"""Slice A: the `score_focus` job runs the rules search when the version froze it (decision 0048).

It reads the facts extracted from each entry, leaves out those the expert rejected, and is `off` when it was not
frozen or the case's topics have no rules. What fails is recorded and logged by kind only, and takes nothing away.
Rules and words are the fixture pack's.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_rule_route
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    run,
    stored,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, open_case, raised, run_numbers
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


def add_fact(admin: psycopg.Connection, h: Any, page: uuid.UUID, *word_ids: str, **fields: Any) -> uuid.UUID:
    fact = uuid.uuid4()
    admin.execute(
        "insert into app.facts (id, case_id, page_id, kind, fields, value, word_ids)"
        " values (%s, %s, %s, 'measurement', %s, 'zz', %s)",
        (fact, h.case_id, page, Jsonb(fields), list(word_ids)),
    )
    return fact


def freeze(admin: psycopg.Connection, h: Any, *routes: str, number: int = 1, **extra: Any) -> None:
    add_focus_version(admin, h.case_id, number, h.expert, frozen(FIXTURE, routes, **extra))


async def test_a_fact_raises_the_entry_its_words_are_in_and_no_other_on_the_page(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    first, page = await rows.entry("zz reading 3 zz other 15 zz")
    admin.execute("update app.record_entries set last_n = 3 where id = %s", (first,))
    second = add_entry(admin, h.case_id, page, 4, last=7)
    add_fact(admin, h, page, "w2", "w3", name="zzcount", value="3")
    add_fact(admin, h, page, "w5", "w6", name="zzlength", value="15")
    freeze(admin, h, "words", "rules")
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 2, 1, 0)
    assert [(r.entry_id, r.reason_key, r.word_ids, r.term_id) for r in await raised(h, "rules")] == [
        (first, "zz_low_measure", ("w2", "w3"), None)
    ]
    piles = stored(admin, h.case_id)
    assert piles[first][0] == "possible" and piles[second][0] == "none"


async def test_a_rejected_fact_raises_nothing(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    _, page = await Rows(admin, seed, h).entry("zz reading 3")
    fact = add_fact(admin, h, page, "w2", "w3", name="zzcount", value="3")
    admin.execute("update app.facts set status = 'rejected' where id = %s", (fact,))
    freeze(admin, h, "words", "rules")
    await run(h)
    assert (await run_numbers(h))["rules"] == ("ran", 1, 0, 0)


async def test_an_entry_with_no_facts_is_searched_for_the_rules_words(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zz took zzpill")
    freeze(admin, h, "words", "rules")
    await run(h)
    assert [(r.entry_id, r.reason_key, r.word_ids) for r in await raised(h, "rules")] == [(entry, "zz_remedy", ("w3",))]


async def test_it_is_off_when_not_frozen_and_when_the_topics_have_no_rules(
    h: Any, admin: psycopg.Connection, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zzpill")
    freeze(admin, h, "words")
    await run(h)
    assert "rules" not in await run_numbers(h)
    freeze(admin, h, "words", "rules", number=2, topic="zz_beta_topic")
    with caplog.at_level(logging.INFO):
        await run(h)
    assert (await run_numbers(h))["rules"] == ("off", 0, 0, 0)
    assert await raised(h, "rules") == [] and stored(admin, h.case_id)[entry][0] == "none"
    assert "rules search not run" in caplog.text


async def test_a_failure_is_recorded_and_takes_nothing_away(
    h: Any,
    admin: psycopg.Connection,
    seed: Seed,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zzpill")
    freeze(admin, h, "words", "rules")
    await run(h)
    before = await raised(h, "rules")
    assert before

    def broken(*_: Any) -> Any:
        raise RuntimeError("zzpill on the page")

    monkeypatch.setattr(focus_rule_route.RuleSearch, "raises", broken)
    with caplog.at_level(logging.WARNING):
        await run(h)
    runs = await run_numbers(h)
    assert runs["rules"] == ("failed", 0, 0, 1) and runs["words"][0] == "ran"
    assert await raised(h, "rules") == before and stored(admin, h.case_id)[entry][0] == "possible"
    assert "RuntimeError" in caplog.text and "zzpill" not in caplog.text
