"""Slice A: the `score_focus` job's meaning search per entry, for a version that froze it (decision 0048).

It fills in the vectors of entries that have none, from text with identifiers stripped (rule 7), then ranks the entries
for each question. A version that froze the whole-page search keeps it. A model that does not answer is a `failed` run
that removes and lowers nothing. Words are made up.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

import psycopg
import pytest

from app.core.ai.pii import Stripped
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_focus_job import (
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
NAME = "Quillon Vexmoor"  # made up
QUESTIONS = [q.text for q in default_library().combine(*FIXTURE.codes).focus_topic_rules("zz_alpha_topic").sub_queries]


class ByWord:
    """A text that says `zzmark` points the way of the pack's questions, every other text (the issue's own words too)
    away from it, so `zzmark` stands for "means the same in other words"."""

    dimensions = 384

    def __init__(self) -> None:
        self.model = "zz-by-word"
        self.given: list[str] = []
        self.fail_on: str | None = None

    def embed(self, texts: Sequence[Stripped]) -> list[tuple[float, ...]]:
        assert all(isinstance(t, Stripped) for t in texts)
        if self.fail_on is not None and any(self.fail_on in t.text for t in texts):
            raise RuntimeError("zzmark could not be embedded")
        self.given += [t.text for t in texts]
        near, away = (1.0, 0.0), (0.0, 1.0)
        return [(*(near if "zzmark" in t.text or t.text in QUESTIONS else away), *([0.0] * 382)) for t in texts]

    def passages(self) -> list[str]:
        return [t for t in self.given if t.startswith("zzbody")]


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
    spy = ByWord()
    async with open_case(
        admin, api_db, worker_dsn, auth_env, seed, storage, FIXTURE, embedder=spy, names=[NAME]
    ) as running:
        running.spy = spy
        yield running


def version(admin: psycopg.Connection, h: Any, number: int = 1, *, by_entry: bool = True, **extra: Any) -> Any:
    flag: dict[str, Any] = {"meaning_by_entry": True} if by_entry else {}
    return add_focus_version(admin, h.case_id, number, h.expert, frozen(FIXTURE, ("words", "meaning"), **flag, **extra))


async def reasons(h: Any) -> dict[Any, set[str | None]]:
    out: dict[Any, set[str | None]] = {}
    for r in await raised(h, "meaning"):
        out.setdefault(r.entry_id, set()).add(r.reason_key)
    return out


async def test_one_line_on_a_mixed_page_is_raised_and_the_rest_of_the_page_is_not(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    rows = Rows(admin, seed, h)
    first, page = await rows.entry("zzbody one two zzbody zzmark three zzbody four")
    admin.execute("update app.record_entries set last_n = 3 where id = %s", (first,))
    line = add_entry(admin, h.case_id, page, 4, last=6)
    last = add_entry(admin, h.case_id, page, 7, last=8)
    others = [(await rows.entry(f"zzbody other {n}"))[0] for n in range(30)]
    version(admin, h)
    await run(h)
    assert (await run_numbers(h))["meaning"][:2] == ("ran", 33) and (await run_numbers(h))["meaning"][3] == 0
    found = await reasons(h)
    assert {"zz_alpha_signs", "zz_alpha_family"} <= (found[line] or set())
    assert "zz_alpha_family" not in found.get(last, set()) and stored(admin, h.case_id)[line][0] == "possible"
    signs = [e for e, why in found.items() if "zz_alpha_signs" in why]
    assert len(signs) == 5, "the pack's number, by rank, although only one is close"
    issue = [e for e, why in found.items() if "issue_text" in why]
    assert len(issue) == 20 and set(issue) <= {first, last, line, *others}
    assert {r.model_id for r in await raised(h, "meaning")} == {"zz-by-word"}


async def test_vectors_are_made_once_from_stripped_text_and_again_when_the_words_or_the_model_change(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    entry, _ = await Rows(admin, seed, h).entry(f"zzbody seen {NAME} today")
    version(admin, h)
    await run(h)
    assert len(h.spy.passages()) == 1
    assert not any(part in text for text in h.spy.given for part in NAME.split()), "a name reached the embedder"
    await run(h)
    assert len(h.spy.passages()) == 1, "a second sort uses the stored vector"
    admin.execute("update app.record_entries set last_n = last_n - 1 where id = %s", (entry,))
    await run(h)
    assert len(h.spy.passages()) == 2
    h.spy.model = "zz-newer"
    await run(h)
    assert len(h.spy.passages()) == 3
    assert admin.execute("select model from app.entry_embeddings where entry_id = %s", (entry,)).fetchall() == [
        ("zz-newer",)
    ]


async def test_a_version_that_froze_the_whole_page_search_keeps_it(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zzbody zzmark", embedding_model="zz-by-word")
    version(admin, h, by_entry=False)
    await run(h)
    assert h.spy.passages() == [] and all("page_meaning" == r.reason_key for r in await raised(h, "meaning"))
    assert admin.execute("select count(*) from app.entry_embeddings where entry_id = %s", (entry,)).fetchone() == (0,)


async def test_a_model_that_does_not_answer_is_a_failed_run_that_removes_and_lowers_nothing(
    h: Any, admin: psycopg.Connection, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    entry, _ = await Rows(admin, seed, h).entry("zzbody zzmark")
    version(admin, h)
    await run(h)
    before = await reasons(h)
    assert before[entry]
    for fail_on in ("zz client", ""):  # the questions only, then everything
        h.spy.fail_on = fail_on
        with caplog.at_level(logging.WARNING):
            await run(h)
        assert (await run_numbers(h))["meaning"] == ("failed", 0, 0, 1)
        assert (await run_numbers(h))["words"][0] == "ran", "the other searches go on"
        assert await reasons(h) == before and stored(admin, h.case_id)[entry][0] == "possible"
    assert "RuntimeError" in caplog.text and "zzmark" not in caplog.text


async def test_entries_that_could_not_be_embedded_are_counted(h: Any, admin: psycopg.Connection, seed: Seed) -> None:
    rows = Rows(admin, seed, h)
    entry, _ = await rows.entry("zzbody zzmark")
    _, page = await rows.entry("zzbody gone")
    admin.execute("delete from app.ocr_words where page_id = %s", (page,))
    version(admin, h)
    await run(h)
    assert (await run_numbers(h))["meaning"] == ("partial", 1, 1, 1)
    assert list(await reasons(h)) == [entry]
