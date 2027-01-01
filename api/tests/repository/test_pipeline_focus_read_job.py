"""Slice A: the `read_focus_entries` job, the AI read of the entries no other search raised (T-07d, decision 0048).

- It follows the sort when the version froze `ai_read` and the `focus_ai_read` flag is on; else the run is `off`.
- It asks only about readable entries outside the must-read core that no other search raised, a batch at a time, with
  identifiers taken out first (rule 7) and without the case lock.
- It can only raise. The lowest grade is stored and changes nothing; an entry with no usable answer is counted as not
  covered, never as having no link.
- It picks up where it stopped, and a later sort asks only about what was not answered. An entry the model answered
  about in two sorts without a usable answer is not paid for again in that version: it stays not covered.
The model is a stand-in that answers from made-up words; no model is ever called.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse, ModelUnavailable
from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.jobs import registry
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_read, focus_read_job, focus_read_repo
from tests.repository.test_pipeline_focus_job import (
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    run,
    stored,
)
from tests.support.ai import CELL_ENV
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, open_case, raised, run_numbers
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]
RECORDED = Path(__file__).parents[1] / "fixtures" / "t07d"
ENTRY = re.compile(r"=== ENTRY (e\d+) ===\n((?:.+\n?)*)")
ISSUE = re.compile(r"^- i\d+: ", re.MULTILINE)
PERSON = "Zzname Zzsurname"


class Reader:
    """Answers about each entry by its made-up words: `zzclear` and `zzmay` raise it, anything else has no link.
    `script` holds what the first calls give instead: an answer, or an error."""

    endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    def __init__(self) -> None:
        self.script: list[dict[str, Any] | Exception | ModelResponse] = []
        self.requests: list[ModelRequest] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        assert request.task_id == "T-07d"
        self.requests.append(request)
        issues = len(ISSUE.findall(request.text))
        step = (
            self.script.pop(0)
            if self.script
            else {"results": [self.about(*m, issues) for m in ENTRY.findall(request.text)]}
        )
        if isinstance(step, Exception):
            raise step
        if isinstance(step, ModelResponse):
            return step
        return ModelResponse(output=step, input_tokens=10, output_tokens=5)

    @staticmethod
    def about(label: str, lines: str, issues: int = 1) -> dict[str, Any]:
        """`zzclear` and `zzmay` link the entry to the first issue of the request; `zzcannot` cannot be assessed."""
        results: list[dict[str, Any]] = [{"issue": f"i{n}", "grade": "none"} for n in range(1, issues + 1)]
        for line in lines.splitlines():
            word_id, _, text = line.partition(" ")
            if text == "zzcannot":
                results[0]["grade"] = "cannot_assess"
            if text in ("zzclear", "zzmay"):
                span = {"from": word_id, "to": word_id}
                results[0] = {"issue": "i1", "grade": text[2:], "reason": "zz_visit", "spans": [span]}
                break
        return {"entry": label, "issue_results": results}

    def asked(self) -> list[int]:
        """How many entries each call was about."""
        return [len(ENTRY.findall(r.text)) for r in self.requests]


def recorded(name: str) -> dict[str, Any]:
    return dict(json.loads((RECORDED / f"{name}.json").read_text())["answer"])


@pytest.fixture
def ai_read_on(admin: psycopg.Connection) -> Iterator[None]:
    set_flag(admin, True)
    try:
        yield
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_ai_read' and scope = 'cell'")


def set_flag(admin: psycopg.Connection, on: bool) -> None:
    admin.execute("delete from app.feature_flags where key = 'focus_ai_read' and scope = 'cell'")
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values ('focus_ai_read', 'cell', null, %s)",
        (on,),
    )


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def reader() -> Reader:
    return Reader()


@pytest.fixture
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    reader: Reader,
) -> AsyncIterator[Any]:
    async with open_case(
        admin,
        api_db,
        worker_dsn,
        auth_env,
        seed,
        storage,
        FIXTURE,
        embedder=FixedEmbedder(),
        bedrock=reader,
        batch_size="10",
        names=(PERSON,),
    ) as running:
        yield running


def freeze(admin: psycopg.Connection, h: Any, *routes: str, number: int = 1, **extra: Any) -> uuid.UUID:
    snapshot = frozen(FIXTURE, routes or ("words", "ai_read"), topic=None, words=("zzword",), **extra)
    return add_focus_version(admin, h.case_id, number, h.expert, snapshot)


class Dated(Rows):
    """Entries with a date outside the period. One with no date is in the must-read core, which is never asked about."""

    async def entry(self, *args: Any, **kwargs: Any) -> Any:
        made = await super().entry(*args, **kwargs)
        self.admin.execute("update app.record_entries set event_date = '2010-02-02' where id = %s", (made[0],))
        return made


def reads(admin: psycopg.Connection, h: Any) -> dict[uuid.UUID, tuple[str, str | None]]:
    found = admin.execute("select entry_id, status, grade from app.focus_ai_reads where case_id = %s", (h.case_id,))
    return {r[0]: (r[1], r[2]) for r in found.fetchall()}


async def ready(h: Any) -> str:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return str(await contract.scoring_status(conn, h.case_id))


def jobs_of(admin: psycopg.Connection, h: Any) -> list[str]:
    found = admin.execute(
        "select status from app.jobs where case_id = %s and kind = 'read_focus_entries' order by created_at",
        (h.case_id,),
    )
    return [r[0] for r in found.fetchall()]


async def test_it_asks_only_about_what_nothing_else_raised_and_can_only_raise(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    by_words, _ = await rows.entry("zzword zzclear")
    unreadable, _ = await rows.entry("zz zzclear", confidence=0.0)
    clear, _ = await rows.entry("zz zzclear zz")
    may, _ = await rows.entry("zz zz zzmay")
    quiet, _ = await rows.entry("zz zz")
    version = freeze(admin, h)
    await run(h)
    piles = {entry: row[0] for entry, row in stored(admin, h.case_id).items()}
    assert piles == {
        by_words: "match", unreadable: "unreadable", clear: "possible", may: "possible", quiet: "none",
    }  # fmt: skip
    assert reads(admin, h) == {
        clear: ("read", "clear"), may: ("read", "may"), quiet: ("read", "none"),
    }  # fmt: skip
    assert reader.asked() == [3], "one call for the batch"
    assert (await run_numbers(h))["ai_read"] == ("ran", 3, 2, 0)
    assert await ready(h) == "ready"
    found = {r.entry_id: r for r in await raised(h, "ai_read")}
    assert set(found) == {clear, may}
    assert (found[clear].reason_key, found[clear].word_ids) == ("zz_visit", ("w2",))
    assert found[clear].prompt_version == focus_read.PROMPT_VERSION
    assert found[clear].model_id == reader.requests[0].model_id
    row = admin.execute(
        "select model_id, prompt_version, batch_id is not null, job_id is not null from app.focus_ai_reads"
        " where entry_id = %s and focus_version_id = %s",
        (clear, version),
    ).fetchone()
    assert row == (reader.requests[0].model_id, focus_read.PROMPT_VERSION, True, True)
    assert [r.entry_id for r in await raised(h, "words")] == [by_words], "another search's raise stays"


async def test_an_entry_of_the_must_read_core_is_never_asked_about(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    core, _ = await rows.entry("zz zzclear")
    other, _ = await rows.entry("zz zz")
    admin.execute("update app.record_entries set event_date = '2020-02-02' where id = %s", (core,))
    admin.execute("update app.record_entries set event_date = '2010-02-02' where id = %s", (other,))
    freeze(admin, h, period_start="2020-01-01", period_end="2020-12-31")
    await run(h)
    assert set(reads(admin, h)) == {other}
    assert (await run_numbers(h))["ai_read"] == ("ran", 1, 0, 0)


async def copied_entry(rows: Dated) -> tuple[uuid.UUID, uuid.UUID]:
    """An entry no search raises, on a page the expert confirmed as a copy of a page whose entry the words raise."""
    _, kept_page = await rows.entry("zzword zz")
    copied, page = await rows.entry("zz zzclear")
    rows.admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (kept_page, page))
    rows.admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage, duplicate_status)"
        " select id, bundle_id, 'extract', 'confirmed' from app.pages where id = %s"
        " on conflict (page_id) do update set duplicate_status = excluded.duplicate_status",
        (page,),
    )
    return copied, page


async def test_the_read_job_is_queued_when_the_only_entry_left_to_ask_about_is_on_a_page_set_aside(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    copied, _ = await copied_entry(Dated(admin, seed, h))
    freeze(admin, h)
    await run(h)
    assert jobs_of(admin, h) == ["done"] and reader.asked() == [1]
    assert reads(admin, h) == {copied: ("read", "clear")}, "it has its answer when the page comes back"
    assert (await run_numbers(h))["ai_read"] == ("ran", 0, 0, 0)
    await run(h)
    assert jobs_of(admin, h) == ["done"], "nothing is left to ask about, so no second job"


async def test_an_entry_with_no_answer_on_a_page_set_aside_is_missed_again_when_the_page_is_back(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    _, page = await copied_entry(rows)
    freeze(admin, h)
    reader.script = [ModelUnavailable("zz")] * 10
    await run(h)
    assert (await run_numbers(h))["ai_read"] == ("ran", 0, 0, 0), "no entry that counts is without an answer"
    admin.execute("update app.page_analysis set duplicate_status = 'kept' where page_id = %s", (page,))
    await run(h)  # as a decision on a copy does
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 1)


async def test_identifiers_never_reach_the_model_and_no_word_reaches_a_log(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, caplog: pytest.LogCaptureFixture
) -> None:
    await Dated(admin, seed, h).entry(f"{PERSON} zzsecretword zzclear")
    freeze(admin, h, issue_text=f"Whether {PERSON} was seen")
    reader.script = [RuntimeError("zzsecretword")]
    with caplog.at_level(logging.DEBUG):
        await run(h)
        await run(h)
    assert len(reader.requests) >= 2
    for request in reader.requests:
        assert "Zzname" not in request.text and "Zzsurname" not in request.text
        assert "zzsecretword" in request.text and "was seen" in request.text
    for hidden in ("zzsecretword", "Zzsurname", "was seen"):
        assert hidden not in caplog.text
    assert [r.word_ids for r in await raised(h, "ai_read")] == [("w4",)], "each word keeps its own id"


@pytest.mark.parametrize("name", ["wrong_word_ids", "missing_entry"])
async def test_a_bad_answer_is_asked_for_once_more_then_counted_as_not_covered(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, name: str
) -> None:
    rows = Dated(admin, seed, h)
    bad, _ = await rows.entry("zz zz zz")
    good, _ = await rows.entry("zz zz")
    freeze(admin, h)
    again = [e for e in recorded(name)["entries"] if e["entry"] == "e1"]
    reader.script = [recorded(name), {"entries": again}]
    await run(h)
    assert reader.asked() == [2, 1]
    assert reads(admin, h) == {bad: ("not_read", None), good: ("read", "none")}
    assert (await run_numbers(h))["ai_read"] == ("partial", 1, 0, 1)
    assert await ready(h) == "ready", "a search that did not cover everything says so; it does not lock the piles"
    assert await raised(h, "ai_read") == []


@pytest.mark.parametrize("name", ["unknown_reason", "free_text"])
async def test_an_answer_outside_the_schema_is_never_stored(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, name: str
) -> None:
    rows = Dated(admin, seed, h)
    await rows.entry("zz zz zz")
    await rows.entry("zz zz")
    freeze(admin, h)
    reader.script = [recorded(name), recorded(name)]
    await run(h)
    assert reader.asked() == [2, 2], "asked once more and no further"
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 2)
    assert {status for status, _ in reads(admin, h).values()} == {"not_read"}


async def test_a_model_that_is_not_there_is_a_failed_search_with_its_count_and_the_sort_still_opens(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    entries = [(await rows.entry("zz zzclear"))[0] for _ in range(3)]
    freeze(admin, h)
    reader.script = [ModelUnavailable("zz")] * 10
    await run(h)
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 3)
    assert {row[0] for row in stored(admin, h.case_id).values()} == {"none"}
    assert set(reads(admin, h)) == set(entries)
    assert jobs_of(admin, h) == ["done"] and await ready(h) == "ready"
    reader.script = []
    await run(h)  # the next sort asks again about what was not answered
    assert (await run_numbers(h))["ai_read"] == ("ran", 3, 3, 0)


async def test_an_entry_without_a_usable_answer_is_asked_about_in_two_sorts_and_stays_not_covered(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    bad, _ = await rows.entry("zz zz zz")
    good, _ = await rows.entry("zz zz")
    freeze(admin, h)
    reader.script = [recorded("unknown_reason")] * 10
    for calls in ([2, 2], [2, 2, 2, 2]):
        await run(h)
        assert reader.asked() == calls
    for _ in range(3):  # as each decision about a page does
        await run(h)
    assert reader.asked() == [2, 2, 2, 2], "the entries were paid for again"
    assert jobs_of(admin, h) == ["done", "done"], "no job is queued to ask nothing"
    assert reads(admin, h) == {bad: ("not_read", None), good: ("not_read", None)}
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 2), "it is never taken for no link"
    assert await ready(h) == "ready"
    reader.script = []
    freeze(admin, h, number=2)
    await run(h)
    assert (await run_numbers(h))["ai_read"] == ("ran", 2, 0, 0), "a new version asks again"


async def test_a_sort_that_found_no_model_there_uses_up_no_try(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    for _ in range(3):
        reader.script = [ModelUnavailable("zz")] * 10
        await run(h)
    reader.script = []
    await run(h)
    assert (await run_numbers(h))["ai_read"] == ("ran", 1, 1, 0)


async def test_a_job_that_died_carries_on_where_it_stopped(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_read, "MAX_ENTRIES", 2)
    monkeypatch.setattr(focus_read_job, "AT_ONCE", 1)
    rows = Dated(admin, seed, h)
    for _ in range(4):
        await rows.entry("zz zzclear")
    freeze(admin, h)
    keep, calls = focus_read_repo.store_batch, 0

    async def dies_once(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ConnectionError("zz")
        await keep(*args, **kwargs)

    monkeypatch.setattr(focus_read_repo, "store_batch", dies_once)
    await run(h)
    assert reader.asked() == [2, 2, 2], "the first batch is not asked about again"
    assert (await run_numbers(h))["ai_read"] == ("ran", 4, 4, 0)
    assert len(await raised(h, "ai_read")) == 4


def dies_after(monkeypatch: pytest.MonkeyPatch, batches: int) -> None:
    """Every try of the job dies once `batches` batches are stored."""
    monkeypatch.setattr(focus_read, "MAX_ENTRIES", 2)
    monkeypatch.setattr(focus_read_job, "AT_ONCE", 1)
    keep, kept = focus_read_repo.store_batch, 0

    async def dies(*args: Any, **kwargs: Any) -> None:
        nonlocal kept
        if kept == batches:
            raise ConnectionError("zz")
        await keep(*args, **kwargs)
        kept += 1

    monkeypatch.setattr(focus_read_repo, "store_batch", dies)


@pytest.mark.parametrize(("stored_first", "expected"), [(0, ("failed", 0, 0, 4)), (1, ("partial", 2, 2, 2))])
async def test_a_job_that_died_for_good_is_a_search_that_failed_and_the_piles_open(
    h: Any,
    admin: psycopg.Connection,
    seed: Seed,
    monkeypatch: pytest.MonkeyPatch,
    stored_first: int,
    expected: tuple[str, int, int, int],
) -> None:
    rows = Dated(admin, seed, h)
    for _ in range(4):
        await rows.entry("zz zzclear")
    freeze(admin, h)
    dies_after(monkeypatch, stored_first)
    await h.enqueue("score_focus")
    await h.drain()
    assert jobs_of(admin, h) == ["failed"]
    assert (await run_numbers(h))["ai_read"] == expected
    assert await ready(h) == "ready"


@pytest.mark.parametrize("same_version", [True, False])
async def test_an_old_read_that_died_does_not_touch_a_later_sort_without_the_search(
    h: Any, admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch, same_version: bool
) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    with monkeypatch.context() as dying:
        dies_after(dying, 0)
        await h.enqueue("score_focus")
        await h.drain()
    assert jobs_of(admin, h) == ["failed"]
    set_flag(admin, False)
    if not same_version:
        freeze(admin, h, number=2)
    await h.enqueue("score_focus")
    await h.drain()
    assert jobs_of(admin, h) == ["failed"], "nothing new was asked"
    assert (await run_numbers(h))["ai_read"] == ("off", 0, 0, 0)
    assert await ready(h) == "ready"


async def test_sorting_again_asks_nothing_twice_and_lowers_nothing(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    linked, _ = await rows.entry("zz zzclear")
    await rows.entry("zz zz")
    freeze(admin, h)
    await run(h)
    before = (stored(admin, h.case_id), await run_numbers(h), await raised(h, "ai_read"))
    await run(h)
    after = (stored(admin, h.case_id), await run_numbers(h), await raised(h, "ai_read"))
    assert len(reader.requests) == 1 and after == before
    assert after[0][linked][0] == "possible"


async def test_a_new_version_asks_again(h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    await run(h)
    freeze(admin, h, number=2)
    await run(h)
    assert len(reader.requests) == 2


async def test_with_the_flag_off_nothing_is_asked_and_the_run_says_off(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    set_flag(admin, False)
    await run(h)
    assert reader.requests == [] and jobs_of(admin, h) == []
    assert (await run_numbers(h))["ai_read"] == ("off", 0, 0, 0)
    assert await ready(h) == "ready"


async def test_a_flag_switched_off_while_the_job_waited_stops_it(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h)
    set_flag(admin, False)
    await run(h)
    await h.enqueue("read_focus_entries")
    assert set((await h.drain()).values()) == {"done"}
    assert reader.requests == []
    assert (await run_numbers(h))["ai_read"] == ("off", 0, 0, 0)


async def test_a_version_that_did_not_freeze_the_search_is_never_read(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await Dated(admin, seed, h).entry("zz zzclear")
    freeze(admin, h, "words")
    await run(h)
    assert reader.requests == [] and jobs_of(admin, h) == []
    assert "ai_read" not in await run_numbers(h)


async def test_with_nothing_left_to_ask_about_the_search_ran(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    await Dated(admin, seed, h).entry("zzword zz")
    freeze(admin, h)
    await run(h)
    assert reader.requests == [] and jobs_of(admin, h) == [], "no job is queued to do nothing"
    assert (await run_numbers(h))["ai_read"] == ("ran", 0, 0, 0)
    assert await ready(h) == "ready"


async def test_a_large_case_is_read_a_batch_at_a_time(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    for _ in range(12):
        await rows.entry("zz zz")
    freeze(admin, h)
    await run(h)
    assert sorted(reader.asked()) == [2, 10]
    assert (await run_numbers(h))["ai_read"] == ("ran", 12, 0, 0)


def test_the_job_does_not_hold_the_case() -> None:
    kind = registry.kinds[contract.READ_FOCUS]
    assert kind.changes_case is False and kind.interactive is False
