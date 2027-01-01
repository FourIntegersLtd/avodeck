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

from app.core.ai.bedrock import ModelRequest, ModelResponse, ModelUnavailable
from app.features.pipeline import focus_read_job, focus_read_repo, focus_runs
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


async def test_an_entry_another_job_of_the_run_got_an_answer_about_meanwhile_is_asked_about_in_a_new_run(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two jobs share a run. The other one stores a `stale` answer after this one listed what it waits for."""
    [(entry, text)] = (await seeded(admin, seed, h, 1)).items()
    other, batch = seed.job(h.case_id, kind="read_focus_entries"), uuid.uuid4()
    for step in ("running", "done"):
        admin.execute("update app.jobs set status = %s where id = %s", (step, other))
    claim = focus_read_repo.claim

    async def after_the_other(*args: Any, **kwargs: Any) -> Any:
        admin.execute(
            "insert into app.focus_ai_reads (entry_id, case_id, focus_version_id, status, grade, times_asked,"
            " prompt_version, batch_id, job_id, page_id, text_version_id, reason_key, word_ids, model_id) select e.id,"
            " r.case_id, r.focus_version_id, 'stale', 'may', 0, r.prompt_version, %s, %s, e.page_id, %s, 'zz_visit',"
            " '{w1}', 'zz-model' from app.focus_runs r, app.record_entries e where r.case_id = %s and e.id = %s",
            (batch, other, text, h.case_id, entry),
        )
        admin.execute(
            "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, text_version_id, batch_id, status,"
            " grade) select r.case_id, r.id, e.id, e.page_id, %s, %s, 'stale', 'may' from app.focus_runs r,"
            " app.record_entries e where r.case_id = %s and e.id = %s",
            (text, batch, h.case_id, entry),
        )
        return await claim(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "claim", after_the_other)
    await run(h)
    first, second = runs(admin, h)
    old, new = results(admin, h)
    assert (old["run_id"], old["status"], old["grade"]) == (first["id"], "stale", "may")
    assert (new["run_id"], new["status"], new["grade"]) == (second["id"], "read", "clear")
    assert new["supersedes_id"] == old["id"]
    found = events(admin, h)
    assert {e["run_id"] for e in found if e["kind"] in ("batch_dispatched", "batch_answered")} == {second["id"]}
    assert sorted(str(e["run_id"]) for e in found if e["kind"] == "run_finished") == sorted(
        [str(first["id"]), str(second["id"])]
    )


def put_read(
    admin: psycopg.Connection, run_id: uuid.UUID, entry: uuid.UUID, job: uuid.UUID, batch: uuid.UUID, status: str,
    grade: str | None, text: uuid.UUID | None,
) -> None:  # fmt: skip
    """What `store_batch` leaves in `focus_ai_reads`: one row for an entry, overwritten by the later answer."""
    admin.execute(
        "insert into app.focus_ai_reads (entry_id, case_id, focus_version_id, status, grade, prompt_version, batch_id,"
        " job_id, page_id, text_version_id, reason_key, word_ids, model_id) select e.id, r.case_id, r.focus_version_id,"
        " %s, %s, r.prompt_version, %s, %s, e.page_id, %s, %s, %s, %s from app.focus_runs r, app.record_entries e"
        " where r.id = %s and e.id = %s"
        " on conflict (entry_id, focus_version_id) do update set status = excluded.status, grade = excluded.grade,"
        " batch_id = excluded.batch_id, reason_key = excluded.reason_key, word_ids = excluded.word_ids,"
        " model_id = excluded.model_id",
        (
            status,
            grade,
            batch,
            job,
            text,
            *(("zz_visit", ["w1"], "zz-model") if grade else (None, [], None)),
            run_id,
            entry,
        ),
    )


def a_config(admin: psycopg.Connection, h: Any) -> focus_runs.RunConfig:
    focus = admin.execute("select id from app.focus_versions where case_id = %s", (h.case_id,)).fetchone()
    assert focus is not None
    return focus_runs.RunConfig(focus[0], "zz-model", "zz.1", "zz-hash", {"zz": "1"}, 8192, {"zz": 1}, None)


async def test_the_late_answer_of_a_stalled_try_is_a_result_too(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    """Two tries of one job: the second stored `not_read`, then the first comes back with an answer, which is stored."""
    [(entry, text)] = (await seeded(admin, seed, h, 1)).items()
    job, early, late = seed.job(h.case_id, kind="read_focus_entries"), uuid.uuid4(), uuid.uuid4()
    async with h.worker_db.job(h.case_id) as conn:
        run_id = await focus_runs.open_run(conn, h.case_id, a_config(admin, h), job_id=job, waiting=[entry])
    for batch, state, grade in ((late, "not_read", None), (early, "read", "clear")):
        put_read(admin, run_id, entry, job, batch, state, grade, text)
        async with h.worker_db.job(h.case_id) as conn:
            await focus_runs.record(conn, h.case_id, run_id, job, [entry], batch)
    async with h.worker_db.job(h.case_id) as conn:  # the try whose row was replaced has nothing more to say
        await focus_runs.record(conn, h.case_id, run_id, job, [entry], late)
        await focus_runs.end(conn, h.case_id, job)
        assert await focus_runs.status(conn, h.case_id, run_id) == "finished"
    old, new = results(admin, h)
    assert (old["batch_id"], old["status"]) == (late, "not_read")
    assert (new["batch_id"], new["status"], new["grade"], new["supersedes_id"]) == (early, "read", "clear", old["id"])


async def test_an_entry_made_again_from_changed_words_is_asked_about_in_a_new_run(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    """Extracting a page again deletes its entries and makes new ones, with new ids."""
    [(entry, text)] = (await seeded(admin, seed, h, 1)).items()
    job, batch = seed.job(h.case_id, kind="read_focus_entries"), uuid.uuid4()
    config = a_config(admin, h)
    async with h.worker_db.job(h.case_id) as conn:
        first = await focus_runs.open_run(conn, h.case_id, config, job_id=job, waiting=[entry])
    put_read(admin, first, entry, job, batch, "read", "clear", text)
    async with h.worker_db.job(h.case_id) as conn:
        await focus_runs.record(conn, h.case_id, first, job, [entry], batch)
    made = admin.execute(
        "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, extraction_version)"
        " select page_id, bundle_id, kind, first_n, last_n, extraction_version from app.record_entries where id = %s"
        " returning id, page_id",
        (entry,),
    ).fetchone()
    assert made is not None
    async with h.worker_db.job(h.case_id) as conn:
        same = await focus_runs.open_run(conn, h.case_id, config, job_id=job, waiting=[made[0]])
    assert same == first, "another entry of the page, over the same words"
    new_words(admin, h.case_id, made[1], "ocr:2")
    admin.execute("delete from app.record_entries where id = %s", (entry,))
    async with h.worker_db.job(h.case_id) as conn:
        assert await focus_runs.open_run(conn, h.case_id, config, job_id=job, waiting=[made[0]]) != first
    [kept] = results(admin, h)
    assert (kept["entry_id"], kept["text_version_id"], kept["grade"]) == (entry, text, "clear")


async def test_a_run_says_which_release_asked_and_how_many_batches_at_once(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job queued by one release may be done by the next, which may strip identifiers another way."""
    await seeded(admin, seed, h, 1)
    monkeypatch.setenv("CODE_VERSION", "zz-queued-by")
    to_ask = focus_read_repo.to_ask

    async def deployed_meanwhile(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setenv("CODE_VERSION", "zz-asked-by")
        return await to_ask(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "to_ask", deployed_meanwhile)
    monkeypatch.setattr(focus_read_job, "checkout_cap", lambda **_: 1)
    await run(h)
    [made] = runs(admin, h)
    assert made["code_version"] == "zz-asked-by"
    assert made["batch_settings"]["batches_at_once"] == 1


async def test_an_entry_the_model_gave_no_answer_about_is_a_result_of_the_run(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await seeded(admin, seed, h, 1)
    reader.script = [ModelUnavailable("zz")]
    await run(h)
    [made] = runs(admin, h)
    [stored] = results(admin, h)
    assert (stored["run_id"], stored["status"], stored["grade"]) == (made["id"], "not_read", None)
    assert "batch_answered" not in {e["kind"] for e in events(admin, h)}
    async with h.worker_db.job(h.case_id) as conn:
        assert await focus_runs.status(conn, h.case_id, made["id"]) == "finished_with_unread"


async def test_an_entry_that_cannot_be_asked_about_is_a_result_of_the_run(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    [(entry, text)] = (await seeded(admin, seed, h, 1)).items()
    monkeypatch.setattr(focus_read_job, "words_of", lambda *_: ())
    await run(h)
    assert reader.requests == []
    [made] = runs(admin, h)
    [stored] = results(admin, h)
    assert (stored["run_id"], stored["entry_id"], stored["status"]) == (made["id"], entry, "not_eligible")
    assert stored["text_version_id"] == text


async def test_the_purge_of_a_case_takes_its_runs_and_nothing_else_can(
    h: Any, admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    """On pages with no page version: the purge order of those arrives with P1c."""
    entry, page = await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    await run(h)
    job, batch = seed.job(h.case_id, kind="read_focus_entries"), uuid.uuid4()
    async with h.worker_db.job(h.case_id) as conn:
        again = await focus_runs.open_run(conn, h.case_id, a_config(admin, h), job_id=job, waiting=[entry])
    put_read(admin, again, entry, job, batch, "read", "clear", None)
    admin.execute("update app.focus_ai_reads set job_id = %s where entry_id = %s", (job, entry))
    async with h.worker_db.job(h.case_id) as conn:
        await focus_runs.record(conn, h.case_id, again, job, [entry], batch)
    old, new = results(admin, h)
    assert new["supersedes_id"] == old["id"], "control: one result points at another"
    for query, key in (
        ("delete from app.focus_versions where case_id = %s", h.case_id),
        ("delete from app.pages where id = %s", page),
    ):
        with pytest.raises(psycopg.Error), admin.transaction():
            admin.execute(query, (key,))
    assert len(results(admin, h)) == 2
    for status in ("processing", "active", "served"):
        admin.execute("update app.cases set status = %s where id = %s", (status, h.case_id))
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(h.case_id),))
        conn.execute("select app.purge_case(%s)", (h.case_id,))
    assert (runs(admin, h), events(admin, h), results(admin, h)) == ([], [], [])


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
