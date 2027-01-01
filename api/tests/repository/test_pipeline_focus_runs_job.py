"""Slice A, P2b: every batch of the AI read belongs to a run that says what was asked and over which words.
The model is a stand-in that answers from made-up words."""

# ruff: noqa: F811  (the imported fixtures are the tests' arguments)

from __future__ import annotations

import logging
import os
import uuid
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.features.pipeline import focus_read_repo, focus_runs
from tests.repository.test_pipeline_focus_job import focus_on, run  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    freeze,
    h,
    reader,
    storage,
)
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]


def rows_of(admin: psycopg.Connection, query: str, *params: Any) -> list[dict[str, Any]]:
    cur = admin.execute(query, params)
    assert cur.description is not None
    names = [c.name for c in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def runs(admin: psycopg.Connection, h: Any) -> list[dict[str, Any]]:
    return rows_of(admin, "select * from app.focus_runs where case_id = %s order by started_at", h.case_id)


def events(admin: psycopg.Connection, h: Any) -> list[dict[str, Any]]:
    return rows_of(admin, "select * from app.focus_run_events where case_id = %s order by seq", h.case_id)


def results(admin: psycopg.Connection, h: Any) -> list[dict[str, Any]]:
    return rows_of(admin, "select * from app.focus_run_results where case_id = %s order by seq", h.case_id)


def new_words(admin: psycopg.Connection, case_id: uuid.UUID, page: uuid.UUID, event: str) -> uuid.UUID:
    """A page's words read again: a new text version on its current picture (made on the first call)."""
    admin.execute(
        "insert into app.page_source_versions (case_id, page_id, source_event) select %s, %s, 'zz:1'"
        " where not exists (select 1 from app.page_source_versions where page_id = %s)",
        (case_id, page, page),
    )
    admin.execute(
        "update app.page_text_versions set superseded_at = now() where page_id = %s and superseded_at is null", (page,)
    )
    made = admin.execute(
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) select %s, %s, id, %s, 2, %s from app.page_source_versions where page_id = %s returning id",
        (case_id, page, os.urandom(32), event, page),
    ).fetchone()
    assert made is not None
    return uuid.UUID(str(made[0]))


async def seeded(admin: psycopg.Connection, seed: Seed, h: Any, count: int) -> dict[uuid.UUID, uuid.UUID]:
    """`count` entries to ask about, each on a page with a text version: entry id to text version id."""
    rows = Dated(admin, seed, h)
    made = {}
    for _ in range(count):
        entry, page = await rows.entry("zz zzclear")
        made[entry] = new_words(admin, h.case_id, page, "ocr:1")
    freeze(admin, h)
    return made


async def test_every_batch_belongs_to_a_run_that_says_what_was_asked(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    texts = await seeded(admin, seed, h, 2)
    await run(h)
    [made] = runs(admin, h)
    request = reader.requests[0]
    assert made["model_id"] == request.model_id
    assert made["prompt_version"] and len(made["prompt_hash"]) == 64
    assert made["pack_versions"] and made["max_output_tokens"] == request.max_tokens
    assert made["batch_settings"]["entries_per_call"] == 30
    found = events(admin, h)
    assert {e["run_id"] for e in found} == {made["id"]}
    sent = [e for e in found if e["kind"] == "batch_dispatched"]
    assert [e["entries"] for e in sent] == [2]
    assert [e["batch_id"] for e in found if e["kind"] == "batch_answered"] == [sent[0]["batch_id"]]
    assert [e["kind"] for e in found].count("run_finished") == 1
    stored = results(admin, h)
    assert {r["entry_id"]: r["text_version_id"] for r in stored} == texts
    assert {(r["run_id"], r["status"], r["grade"]) for r in stored} == {(made["id"], "read", "clear")}
    async with h.worker_db.job(h.case_id) as conn:
        assert await focus_runs.status(conn, h.case_id, made["id"]) == "finished"


async def test_a_resumed_job_keeps_the_same_run(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seeded(admin, seed, h, 2)
    keep, calls = focus_read_repo.store_batch, 0

    async def dies_once(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("zz")
        return await keep(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "store_batch", dies_once)
    await run(h)
    assert calls == 2
    [made] = runs(admin, h)
    assert {r["run_id"] for r in results(admin, h)} == {made["id"]}


async def test_a_rerun_after_a_text_change_is_a_new_run_and_the_old_result_stays(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    [(entry, first)] = (await seeded(admin, seed, h, 1)).items()
    page = admin.execute("select page_id from app.record_entries where id = %s", (entry,)).fetchone()
    assert page is not None
    invoke, made = reader.invoke, list[uuid.UUID]()

    async def read_again_meanwhile(request: ModelRequest) -> ModelResponse:
        if not made:
            made.append(new_words(admin, h.case_id, page[0], "ocr:2"))
        return await invoke(request)

    monkeypatch.setattr(reader, "invoke", read_again_meanwhile)
    await run(h)
    old_run, new_run = runs(admin, h)
    old, new = results(admin, h)
    assert (old["run_id"], old["status"], old["grade"], old["text_version_id"]) == (
        old_run["id"],
        "stale",
        "clear",
        first,
    )
    assert (new["run_id"], new["status"], new["text_version_id"]) == (new_run["id"], "read", made[0])
    assert old["supersedes_id"] is None and new["supersedes_id"] == old["id"]


async def test_no_event_or_log_line_holds_text_a_fingerprint_or_a_word_id(
    h: Any, admin: psycopg.Connection, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    await seeded(admin, seed, h, 2)
    with caplog.at_level(logging.DEBUG, logger="app"):
        await run(h)
    columns = {r["column_name"] for r in rows_of(
        admin,
        "select column_name from information_schema.columns where table_schema = 'app' and table_name = %s",
        "focus_run_events",
    )}  # fmt: skip
    assert columns == {"seq", "case_id", "run_id", "kind", "job_id", "batch_id", "entry_id", "state", "entries", "at"}
    fingerprints = [bytes(r["words_fingerprint"]).hex() for r in rows_of(
        admin, "select words_fingerprint from app.page_text_versions where case_id = %s", h.case_id
    )]  # fmt: skip
    told = caplog.text + str(events(admin, h))
    for secret in ("zzclear", "w2", *fingerprints):
        assert secret not in told
