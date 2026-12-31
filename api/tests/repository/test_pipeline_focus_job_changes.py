"""Slice A: focused review scoring when entries change, when a run fails and when runs overlap (decision 0039).

- An entry split by the date repair is scored again: every piece has a pile, and the kept piece does not keep the word
  ids of text that is now in another piece.
- Scores are stored in one transaction at the end of a run, so a run that fails part way leaves nothing half-finished;
  every entry has a pile after a run that finished, and `entry_bands` leaves out entries on set-aside pages.
- Confirming twice queues one `score_focus` job until it starts; a run whose version was replaced while it ran stores
  nothing for the old version.
- The embedder is never asked while a database transaction is open.
Pages and words are made up and carry no topic of the launch packs.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import psycopg
import pytest

from app.core.ai.pii import Stripped
from app.core.contracts import focus as contract
from app.core.contracts.set_aside import not_set_aside_sql
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_job, focus_text
from app.features.pipeline.paths import word_purpose
from tests.repository.test_pipeline_focus_job import (
    BANDS,
    FixedEmbedder,
    Rows,
    focus_on,  # noqa: F401  (fixture)
    open_harness,
    run,
    snapshot,
    stored,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


def unsorted(admin: psycopg.Connection, case_id: uuid.UUID, version: uuid.UUID) -> set[uuid.UUID]:
    """The entries on pages not set aside that have no pile for the version."""
    found = admin.execute(
        "select e.id from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and "
        + not_set_aside_sql("p")
        + " and not exists (select 1 from app.entry_focus_scores s"
        " where s.entry_id = e.id and s.focus_version_id = %s)",
        (case_id, version),
    )
    return {row[0] for row in found.fetchall()}


async def write_words(
    h: Any,
    admin: psycopg.Connection,
    seed: Seed,
    lines: list[list[str]],
    *,
    n: int = 1,
    document: uuid.UUID | None = None,
) -> uuid.UUID:
    """One page (number `n`) whose words are laid out one printed line per list, top to bottom."""
    page = seed.page(h.case_id, document or seed.document(h.case_id), n)
    words = [(text, row) for row, line in enumerate(lines) for text in line]
    async with h.api_db.request(scope_for(h.expert)) as conn:
        for at, (text, row) in enumerate(words, start=1):
            top = 10 * row
            sealed = await h.crypto.encrypt(conn, h.case_id, text.encode(), purpose=word_purpose(page, f"w{at}"))
            admin.execute(
                "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                (page, h.case_id, at, f"w{at}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
            )
    return page


@pytest.mark.usefixtures("focus_on")
async def test_an_entry_split_by_the_date_repair_is_scored_again_so_no_entry_is_in_no_pile(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        lines = [
            ["Header", "page", "one"],  # w1-3
            ["01-Mar-2019", "seen", "here"],  # w4-6
            ["08-Mar-2019", "seen", "zebra"],  # w7-9
            ["15-Mar-2019", "seen", "fine"],  # w10-12
            ["Footer", "end"],  # w13-14
        ]
        page = await write_words(h, admin, seed, lines)
        whole = add_entry(admin, h.case_id, page, 4, last=12)
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        await run(h)
        before = stored(admin, h.case_id, version)
        assert before[whole][0] == "match" and before[whole][2][0]["word_ids"] == ["w9"]

        resp = await h.client.post(f"/v1/cases/{h.case_id}/repair-fact-dates")
        assert resp.status_code == 202
        assert set((await h.drain()).values()) == {"done"}

        ranges = admin.execute(
            "select id, first_n, last_n from app.record_entries where page_id = %s order by first_n", (page,)
        ).fetchall()
        assert [(r[1], r[2]) for r in ranges] == [(4, 6), (7, 9), (10, 12)], "the card was split"
        after = stored(admin, h.case_id, version)
        assert set(after) == {r[0] for r in ranges}, "every piece has a pile, none is left unscored"
        assert after[whole][0] == "none" and after[whole][2] == [], "the kept piece no longer holds the old word ids"
        middle = ranges[1][0]
        assert after[middle][0] == "match" and after[middle][2][0]["word_ids"] == ["w9"]
        assert unsorted(admin, h.case_id, version) == set()


@pytest.mark.usefixtures("focus_on")
async def test_a_run_that_fails_part_way_leaves_no_scores_and_the_version_is_not_complete(
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        for text in ("chest pain", "nothing here", "more of it"):
            await rows.entry(text)
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        monkeypatch.setattr(focus_job, "PAGES_PER_TRANSACTION", 1)
        real = h.crypto.decrypt
        opened_words = {"n": 0}

        async def flaky(*args: Any, **kwargs: Any) -> bytes:
            opened_words["n"] += 1
            if opened_words["n"] > 2:  # the first page opens, the second fails
                raise RuntimeError("the key service is down")
            return await real(*args, **kwargs)  # type: ignore[no-any-return]

        monkeypatch.setattr(h.crypto, "decrypt", flaky)
        await h.enqueue("score_focus")
        assert "done" not in set((await h.drain()).values())
        assert stored(admin, h.case_id, version) == {}, "no half-finished piles"
        async with api_db.request(scope_for(h.expert)) as conn:
            half = await contract.entry_bands(conn, h.case_id)
        assert half.rows == [] and len(unsorted(admin, h.case_id, version)) == 3

        monkeypatch.setattr(h.crypto, "decrypt", real)
        again = await h.enqueue("score_focus")  # the failed job stays in the list, so look at the new one
        assert (await h.drain())[again] == "done"
        async with api_db.request(scope_for(h.expert)) as conn:
            whole = await contract.entry_bands(conn, h.case_id)
        assert unsorted(admin, h.case_id, version) == set() and sum(whole.counts.values()) == 3


@pytest.mark.usefixtures("focus_on")
async def test_the_bands_are_not_complete_while_an_entry_has_no_row_and_leave_out_set_aside_pages(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        kept, kept_page = await rows.entry("chest pain")
        _, aside_page = await rows.entry("chest pain")
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        admin.execute("update app.pages set quarantined = true where id = %s", (aside_page,))
        async with api_db.request(scope_for(h.expert)) as conn:
            got = await contract.entry_bands(conn, h.case_id)
        assert [r.entry_id for r in got.rows] == [kept], "an entry on a set-aside page is left out"
        assert got.counts == {**dict.fromkeys(BANDS, 0), "match": 1}
        assert unsorted(admin, h.case_id, version) == set()
        added = add_entry(admin, h.case_id, kept_page, 3, last=4, kind="note")
        assert unsorted(admin, h.case_id, version) == {added}


@pytest.mark.usefixtures("focus_on")
async def test_confirming_twice_queues_one_scoring_job_until_it_starts(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        async with api_db.request(scope_for(h.expert)) as conn:
            first = await focus_job.enqueue_focus_scoring(conn, h.case_id, version)
        async with api_db.request(scope_for(h.expert)) as conn:
            second = await focus_job.enqueue_focus_scoring(conn, h.case_id, version)
        assert first is not None and first == second
        count = "select count(*) from app.jobs where case_id = %s and kind = 'score_focus'"
        assert admin.execute(count, (h.case_id,)).fetchone() == (1,)
        assert set((await h.drain()).values()) == {"done"}
        async with api_db.request(scope_for(h.expert)) as conn:
            third = await focus_job.enqueue_focus_scoring(conn, h.case_id, version)
        assert third is not None and third != first, "a finished job does not stand in for a new one"


@pytest.mark.usefixtures("focus_on")
async def test_a_run_whose_version_was_replaced_while_it_ran_stores_nothing_for_the_old_version(
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        await Rows(admin, seed, h).entry("chest pain")
        one = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        real = focus_text.open_words
        confirmed: list[uuid.UUID] = []

        async def confirm_another(*args: Any, **kwargs: Any) -> Any:
            if not confirmed:
                confirmed.append(add_focus_version(admin, h.case_id, 2, h.expert, snapshot("zebra")))
            return await real(*args, **kwargs)

        monkeypatch.setattr(focus_job, "_open_words", confirm_another)
        await run(h)
        assert stored(admin, h.case_id, one) == {}, "the newer version's own job scores it"


class WatchingEmbedder(FixedEmbedder):
    """Notes how many worker connections sit inside an open transaction while it is asked to embed."""

    def __init__(self, admin: psycopg.Connection) -> None:
        super().__init__()
        self.admin = admin
        self.open_during_call: list[int] = []

    def embed(self, texts: Sequence[Stripped]) -> list[tuple[float, ...]]:
        self.open_during_call.append(self._still_open())
        return super().embed(texts)

    def _still_open(self) -> int:
        """The queue's own short queries can be caught between statements, so give them up to two seconds to
        finish. A transaction held by the job asking to embed cannot close until this returns."""
        deadline = time.monotonic() + 2
        while True:
            row = self.admin.execute(
                "select count(*) from pg_stat_activity"
                " where datname = current_database() and usename = 'app_worker' and state like 'idle in transaction%%'"
            ).fetchone()
            count = int(row[0]) if row else -1
            if count == 0 or time.monotonic() > deadline:
                return count
            time.sleep(0.05)


@pytest.mark.usefixtures("focus_on")
async def test_the_embedder_is_never_asked_inside_an_open_database_transaction(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    embedder = WatchingEmbedder(admin)
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage, embedder=embedder) as h:
        entry, _ = await Rows(admin, seed, h).entry("Eczema review settled", embedding_model="zz-fixed")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        await run(h)
        assert stored(admin, h.case_id)[entry][0] == "possible", "the embedder did answer"
        assert embedder.open_during_call and set(embedder.open_during_call) == {0}
