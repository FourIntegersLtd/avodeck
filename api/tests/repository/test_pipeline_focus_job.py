"""Slice A: the `score_focus` job sorts each record entry into a pile for the confirmed focus (decision 0039).

- It runs only while the `focus_filter` flag is on and the case has a confirmed focus version; else it writes nothing.
- It reads each entry's words (decrypted in the worker), scores them with `pipeline/focus.py` and stores one row per
  (entry, version): the band, a score and the ids of the words found. Never text (rule 6). Rerunning changes nothing
  but what changed; a new version scores again beside the old one.
- A page embedding raises `none` to `possible` only when the embedder works and the stored vector is from the same
  model; any other case leaves the words' answer alone.
- `entry_bands` (`core/contracts/focus.py`) counts the piles for a version.
- `enqueue_focus_scoring` queues the job (the setup slice calls it when
  the expert confirms). Finishing a bundle queues it too, and a failure to queue never fails the bundle.
Pages and words are made up and carry no topic of the launch packs.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

import psycopg
import pytest

from app.core.ai.pii import Stripped
from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.packs import default_library
from app.core.pdf import embedded_words, split_pages
from app.core.storage import CaseFileStorage
from app.features.pipeline import focus_job
from app.features.pipeline.paths import word_purpose
from tests.repository.test_pipeline_record_entries import add_entry, answer_with, opened, two_entries
from tests.repository.test_pipeline_support import harness, text_pdf
from tests.support.ai import ScriptedBedrock
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BANDS = ("match", "possible", "always", "unreadable", "none")


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def focus_on(admin: psycopg.Connection) -> Iterator[None]:
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values ('focus_filter', 'cell', null, true)"
        " on conflict do nothing"
    )
    try:
        yield
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


def choose(admin: psycopg.Connection, case_id: uuid.UUID, enabled: bool | None = True) -> None:
    """The expert's own choice for the case (beneath the flag): on by default in these tests; None leaves it unmade."""
    admin.execute("delete from app.focus_case_choices where case_id = %s", (case_id,))
    if enabled is not None:
        admin.execute(
            "insert into app.focus_case_choices (case_id, enabled, set_by)"
            " values (%s, %s, (select named_expert_id from app.cases where id = %s))",
            (case_id, enabled, case_id),
        )


def snapshot(*words: str) -> dict[str, Any]:
    issue = str(uuid.uuid4())
    return {
        "issues": [{"id": issue, "number": 1, "text": "An issue"}],
        "terms": [{"id": str(uuid.uuid4()), "issue_id": issue, "term": w, "pack_topic_key": None} for w in words],
    }


class FixedEmbedder:
    """Every question and page is the same direction, unless `fail` is set."""

    model = "zz-fixed"
    dimensions = 384

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def embed(self, texts: Sequence[Stripped]) -> list[tuple[float, ...]]:
        if self.fail:
            raise RuntimeError("the embedder is not available")
        return [(1.0,) + (0.0,) * 383 for _ in texts]


class Rows:
    """Pages with one entry each, made on the admin connection; the words are sealed the way the pipeline seals them."""

    def __init__(self, admin: psycopg.Connection, seed: Seed, h: Any) -> None:
        self.admin, self.h = admin, h
        self.document = seed.document(h.case_id)
        self.seed = seed
        self.n = 0

    async def entry(
        self,
        text: str,
        *,
        kind: str = "consultation",
        confidence: float | None = 0.9,
        source_type: str | None = "primary_care_record",
        embedding_model: str | None = None,
    ) -> tuple[uuid.UUID, uuid.UUID]:
        from tests.support.db import scope_for as scope

        self.n += 1
        page = self.seed.page(self.h.case_id, self.document, self.n)
        self.admin.execute(
            "update app.pages set ocr_confidence = %s, source_type = %s where id = %s", (confidence, source_type, page)
        )
        words = text.split()
        async with self.h.api_db.request(scope(self.h.expert)) as conn:
            for at, word in enumerate(words, start=1):
                sealed = await self.h.crypto.encrypt(
                    conn, self.h.case_id, word.encode(), purpose=word_purpose(page, f"w{at}")
                )
                self.admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page, self.h.case_id, at, f"w{at}", sealed, [0, 0, 1, 0, 1, 1, 0, 1]),
                )
        if embedding_model is not None:
            vector = "[" + ",".join(["1"] + ["0"] * 383) + "]"
            self.admin.execute(
                "insert into app.page_embeddings (page_id, bundle_id, model, embedding)"
                " values (%s, (select bundle_id from app.cases where id = %s), %s, %s::extensions.vector)",
                (page, self.h.case_id, embedding_model, vector),
            )
        return add_entry(self.admin, self.h.case_id, page, 1, last=len(words), kind=kind), page


async def run(h: Any) -> None:
    await h.enqueue("score_focus")
    assert set((await h.drain()).values()) == {"done"}


def stored(
    admin: psycopg.Connection, case: uuid.UUID, version: uuid.UUID | None = None
) -> dict[uuid.UUID, tuple[Any, ...]]:
    rows = admin.execute(
        "select entry_id, band, score, matched, focus_version_id from app.entry_focus_scores where case_id = %s"
        " and (%s::uuid is null or focus_version_id = %s)",
        (case, version, version),
    ).fetchall()
    return {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}


def open_harness(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    **extra: Any,
) -> Any:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    choose(admin, case_id)
    return harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=None,
        **extra,
    )


# Scoring -------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("focus_on")
async def test_each_entry_lands_in_its_pile_and_the_row_holds_ids_and_no_text(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        found, found_page = await rows.entry("Seen with chest pain today")
        plain, _ = await rows.entry("Eczema review settled")
        faint, _ = await rows.entry("Eczema review settled", confidence=0.3)
        letter, _ = await rows.entry("Eczema review settled", kind="letter")
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain", "zebra"))
        await run(h)
        got = stored(admin, h.case_id)
        assert {k: v[0] for k, v in got.items()} == {
            found: "match",
            plain: "none",
            faint: "unreadable",
            letter: "always",
        }
        assert all(v[3] == version for v in got.values())
        matched = got[found][2]
        assert [(m["page_id"], m["word_ids"]) for m in matched] == [(str(found_page), ["w3", "w4"])]
        assert set(matched[0]) == {"term_id", "page_id", "word_ids"}
        assert got[found][1] > 0 and got[plain][2] == []
        everything = json.dumps([[str(c) for c in v] for v in got.values()]).lower()
        assert "chest" not in everything and "pain" not in everything


@pytest.mark.usefixtures("focus_on")
async def test_an_unreadable_entry_keeps_the_words_that_were_found_in_it(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        faint, _ = await rows.entry("chest pain", confidence=0.2)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        band, _, matched, _ = stored(admin, h.case_id)[faint]
        assert band == "unreadable" and len(matched) == 1


async def test_the_job_writes_nothing_while_the_flag_is_off(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        await Rows(admin, seed, h).entry("chest pain")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        assert stored(admin, h.case_id) == {}


@pytest.mark.usefixtures("focus_on")
async def test_the_job_writes_nothing_for_a_case_with_no_confirmed_focus(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        await Rows(admin, seed, h).entry("chest pain")
        await run(h)
        assert stored(admin, h.case_id) == {}


@pytest.mark.usefixtures("focus_on")
async def test_running_again_updates_the_rows_in_place(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        faint, page = await rows.entry("Eczema review settled", confidence=0.3)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        await run(h)
        first = stored(admin, h.case_id)
        assert first[faint][0] == "unreadable"
        await run(h)
        assert stored(admin, h.case_id) == first, "nothing changed, so nothing changes"
        admin.execute(
            "update app.pages set ocr_confidence = 0.9 where bundle_id = (select bundle_id from app.cases"
            " where id = %s)",
            (h.case_id,),
        )
        await run(h)
        again = stored(admin, h.case_id)
        assert len(again) == 1 and again[faint][0] == "none"


@pytest.mark.usefixtures("focus_on")
async def test_a_new_version_is_scored_beside_the_old_one(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        entry, _ = await Rows(admin, seed, h).entry("Seen with chest pain today")
        one = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        await run(h)
        two = add_focus_version(admin, h.case_id, 2, h.expert, snapshot("chest pain"))
        await run(h)
        assert stored(admin, h.case_id, one)[entry][0] == "none"
        assert stored(admin, h.case_id, two)[entry][0] == "match"
        async with api_db.request(scope_for(h.expert)) as conn:
            old = await contract.entry_bands(conn, h.case_id, 1)
            new = await contract.entry_bands(conn, h.case_id, 2)
        assert old.counts == {**dict.fromkeys(BANDS, 0), "none": 1}
        assert new.counts == {**dict.fromkeys(BANDS, 0), "match": 1}
        assert [(r.entry_id, r.band) for r in new.rows] == [(entry, "match")]


@pytest.mark.usefixtures("focus_on")
async def test_the_piles_are_counted_for_people_who_may_see_the_case_only(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        rows = Rows(admin, seed, h)
        await rows.entry("chest pain")
        await rows.entry("nothing")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        async with api_db.request(scope_for(h.expert)) as conn:
            mine = await contract.entry_bands(conn, h.case_id)
        async with api_db.request(scope_for(seed.person())) as conn:
            theirs = await contract.entry_bands(conn, h.case_id)
        assert mine.counts == {**dict.fromkeys(BANDS, 0), "match": 1, "none": 1}
        assert theirs.counts == dict.fromkeys(BANDS, 0) and theirs.rows == []


# The embedding signal ----------------------------------------------------------------------------------------


@pytest.mark.usefixtures("focus_on")
@pytest.mark.parametrize(
    ("embedder", "stored_model", "expected"),
    [
        (FixedEmbedder(), "zz-fixed", "possible"),
        (FixedEmbedder(), "another-model", "none"),
        (FixedEmbedder(), None, "none"),
        (FixedEmbedder(fail=True), "zz-fixed", "none"),
    ],
    ids=["similar", "other-model", "no-vector", "embedder-down"],
)
async def test_a_similar_page_is_possible_only_when_the_embedder_and_the_vector_agree(
    embedder: FixedEmbedder,
    stored_model: str | None,
    expected: str,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage, embedder=embedder) as h:
        entry, _ = await Rows(admin, seed, h).entry("Eczema review settled", embedding_model=stored_model)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        await run(h)
        assert stored(admin, h.case_id)[entry][0] == expected


# Queueing ---------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("focus_on")
async def test_confirming_a_focus_queues_one_scoring_job(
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
            queued = await focus_job.enqueue_focus_scoring(conn, h.case_id, version)
        assert queued is not None
        kinds = [r[0] for r in admin.execute("select kind from app.jobs where id = %s", (queued,))]
        assert kinds == ["score_focus"]


async def test_nothing_is_queued_while_the_flag_is_off(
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
            assert await focus_job.enqueue_focus_scoring(conn, h.case_id, version) is None
        assert h.job_ids() == []


# The expert's choice, beneath the flag (decision 0039, amended) -----------------------------------------


async def test_the_job_writes_nothing_while_the_flag_is_off_even_with_the_choice_on(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id, True)
        await Rows(admin, seed, h).entry("chest pain")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        assert stored(admin, h.case_id) == {}


@pytest.mark.usefixtures("focus_on")
async def test_a_queued_job_does_nothing_and_finishes_cleanly_when_the_choice_is_off(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        await Rows(admin, seed, h).entry("chest pain")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        choose(admin, h.case_id, False)
        await run(h)  # asserts every job is done
        assert stored(admin, h.case_id) == {}


@pytest.mark.usefixtures("focus_on")
async def test_the_account_default_moves_no_case_already_made(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id, False)
        admin.execute("update app.people set focus_review_default = true where id = %s", (h.expert,))
        await Rows(admin, seed, h).entry("chest pain")
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        assert stored(admin, h.case_id) == {}  # the case is off, whatever the account says
        choose(admin, h.case_id, True)
        admin.execute("update app.people set focus_review_default = false where id = %s", (h.expert,))
        await run(h)
        assert len(stored(admin, h.case_id)) == 1  # and on when the case is on


@pytest.mark.usefixtures("focus_on")
async def test_switching_a_case_off_deletes_no_scores_and_switching_on_again_scores_the_newest_version(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        await Rows(admin, seed, h).entry("chest pain")
        first = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("chest pain"))
        await run(h)
        before = stored(admin, h.case_id, first)
        assert len(before) == 1
        choose(admin, h.case_id, False)
        second = add_focus_version(admin, h.case_id, 2, h.expert, snapshot("chest pain"))
        await run(h)  # a job that runs while it is off scores nothing new and removes nothing
        assert stored(admin, h.case_id) == before
        choose(admin, h.case_id, True)
        await run(h)
        assert len(stored(admin, h.case_id, second)) == 1
        assert stored(admin, h.case_id, first) == before


@pytest.mark.usefixtures("focus_on")
async def test_nothing_is_queued_when_the_choice_is_off(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    async with open_harness(admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        version = add_focus_version(admin, h.case_id, 1, h.expert, snapshot("zebra"))
        choose(admin, h.case_id, False)
        async with api_db.request(scope_for(h.expert)) as conn:
            assert await focus_job.enqueue_focus_scoring(conn, h.case_id, version) is None
        assert h.job_ids() == []


@pytest.mark.usefixtures("focus_on")
async def test_a_bundle_queues_no_scoring_when_the_choice_is_off(
    tmp_path: Any,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    document, bedrock = bundle_for(None)
    async with await opened(tmp_path, bedrock, admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id, False)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("seen"))
        await h.upload(document)
        assert set((await h.drain()).values()) == {"done"}
        kinds = [r[0] for r in admin.execute("select kind from app.jobs where case_id = %s", (h.case_id,))]
        assert "score_focus" not in kinds


def bundle_for(h: Any) -> Any:
    pack = default_library().combine(*LAUNCH.codes)
    document = text_pdf([["Seen on 12/03/2024", "by the nurse", "blood pressure fine"]])
    words = embedded_words(split_pages(document)[0]).words
    return document, ScriptedBedrock([answer_with(pack, "", words, two_entries(pack, words))])


@pytest.mark.usefixtures("focus_on")
async def test_finishing_a_bundle_scores_its_entries_when_the_case_has_a_confirmed_focus(
    tmp_path: Any,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    document, bedrock = bundle_for(None)
    async with await opened(tmp_path, bedrock, admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("seen"))
        await h.upload(document)
        assert set((await h.drain()).values()) == {"done"}
        kinds = [r[0] for r in admin.execute("select kind from app.jobs where case_id = %s", (h.case_id,))]
        assert "score_focus" in kinds
        bands = sorted(v[0] for v in stored(admin, h.case_id).values())
        assert bands == ["match", "none"]


@pytest.mark.usefixtures("focus_on")
async def test_a_bundle_with_no_confirmed_focus_queues_no_scoring(
    tmp_path: Any,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    document, bedrock = bundle_for(None)
    async with await opened(tmp_path, bedrock, admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id)
        await h.upload(document)
        assert set((await h.drain()).values()) == {"done"}
        kinds = [r[0] for r in admin.execute("select kind from app.jobs where case_id = %s", (h.case_id,))]
        assert "score_focus" not in kinds


@pytest.mark.usefixtures("focus_on")
async def test_a_failure_to_queue_scoring_never_fails_the_bundle_and_logs_no_text(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Any,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    document, bedrock = bundle_for(None)
    async with await opened(tmp_path, bedrock, admin, api_db, worker_dsn, auth_env, seed, storage) as h:
        choose(admin, h.case_id)
        add_focus_version(admin, h.case_id, 1, h.expert, snapshot("seen"))
        real = h.registry.enqueue

        async def refuse(conn: Any, case_id: uuid.UUID, kind: str) -> uuid.UUID:
            if kind == "score_focus":
                raise RuntimeError("the queue refused Seen with chest pain")
            return await real(conn, case_id, kind)  # type: ignore[no-any-return]

        monkeypatch.setattr(h.registry, "enqueue", refuse)
        with caplog.at_level(logging.DEBUG):
            await h.upload(document)
            assert set((await h.drain()).values()) == {"done"}
        assert "score_focus" not in [
            r[0] for r in admin.execute("select kind from app.jobs where case_id = %s", (h.case_id,))
        ]
        assert "chest pain" not in caplog.text and "nurse" not in caplog.text
