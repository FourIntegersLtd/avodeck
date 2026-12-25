"""A page with no picture hash is not "compared as a copy" (PR 395): it is compared once it has one, and bundles that
were marked compared without one are compared by a job of their own (migration 0167). No model or reading service is
asked for anything. The pages are made up; only the decode is replaced, at the sandbox call.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import psycopg
import pytest

from app.core import sandbox
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import parsing, service
from tests.repository.test_pipeline_support import Harness, empty_answer, harness, text_pdf
from tests.support.ai import ScriptedBedrock
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

LETTER = [
    "Practice letter about the review appointment on 03/04/2024",
    "Blood pressure 128/82 and weight 71 kg were recorded",
    "Please book a further review in six weeks with the team",
]
OTHER = [LETTER[0], "Blood pressure 138/82 and weight 71 kg were recorded", LETTER[2]]
SWEEP = "pipeline_compare_copies"


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def model() -> ScriptedBedrock:
    pack = default_library().combine(*LAUNCH.codes)
    return ScriptedBedrock([empty_answer(pack.source_types()[0]["key"])])


@pytest.fixture
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    model: ScriptedBedrock,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Harness]:
    monkeypatch.setattr(service, "STORAGE_CONCURRENCY", 1)  # pages are hashed one after another, in page order
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        bedrock=model,
    ) as made:
        yield made


def failing(monkeypatch: pytest.MonkeyPatch, *calls: int) -> Callable[[], int]:
    """The decode crashes on these calls (the first is 1). Returns how many calls there have been."""
    real = sandbox.run
    made = 0

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal made
        if fn is not parsing.picture_hash:
            return await real(fn, *args, **kwargs)
        made += 1
        if made in calls:
            raise sandbox.SandboxError("crashed")
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(sandbox, "run", run)
    return lambda: made


def notes(h: Harness) -> list[tuple[bool, bool, bool]]:
    """For each page in order: has a picture hash, was compared, points at an original."""
    return h.admin.execute(
        "select a.phash is not null, a.duplicate_checked_at is not null, p.duplicate_of_page_id is not null"
        " from app.pages p join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        (h.case_id,),
    ).fetchall()


async def read(h: Harness) -> None:
    await h.upload(text_pdf([LETTER, LETTER, OTHER]))
    assert set((await h.drain()).values()) == {"done"}


async def test_one_crash_of_the_decode_is_tried_again(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    made = failing(monkeypatch, 1)
    await read(h)
    assert made() == 4, "three pages and one more try"
    assert notes(h) == [(True, True, False), (True, True, True), (True, True, False)]


@pytest.mark.parametrize(("calls", "without"), [((1, 2), 0), ((2, 3), 1)], ids=["the original", "the copy"])
async def test_a_page_with_no_hash_is_compared_once_it_has_one(
    h: Harness, monkeypatch: pytest.MonkeyPatch, calls: tuple[int, int], without: int
) -> None:
    failing(monkeypatch, *calls)
    await read(h)
    got = notes(h)
    assert got[without][:2] == (False, False), "a page with no hash is not marked compared"
    assert not any(copy for _, _, copy in got)
    monkeypatch.undo()
    await h.enqueue("process_pages")
    assert set((await h.drain()).values()) == {"done"}
    assert [n[0] and n[1] for n in notes(h)] == [True, True, True]
    assert [copy for _, _, copy in notes(h)] == [False, True, False]


async def test_a_bundle_marked_compared_without_hashes_is_compared_by_its_own_job(
    h: Harness, model: ScriptedBedrock, worker_dsn: str
) -> None:
    await read(h)
    asked = len(model.requests)
    bundle = h.admin.execute("select bundle_id from app.cases where id = %s", (h.case_id,)).fetchone()
    assert bundle is not None
    # What the earlier code left after the decode crashed on every page: no hashes, all "compared", no copy.
    h.admin.execute("update app.pages set duplicate_of_page_id = null where bundle_id = %s", bundle)
    h.admin.execute(
        "update app.page_analysis set phash = null, minhash = null, duplicate_status = null,"
        " duplicate_checked_at = now() where bundle_id = %s",
        bundle,
    )
    jobs_before = len(h.job_ids())

    async def sweep() -> None:
        async with await psycopg.AsyncConnection.connect(worker_dsn, autocommit=True) as conn:
            await h.registry.sweeps[SWEEP](conn)

    await sweep()
    assert len(h.job_ids()) == jobs_before + 1
    await sweep()
    assert len(h.job_ids()) == jobs_before + 1, "safe to run again"
    assert set((await h.drain()).values()) == {"done"}
    assert notes(h) == [(True, True, False), (True, True, True), (True, True, False)]
    assert len(model.requests) == asked, "no paid call"
    await sweep()
    assert len(h.job_ids()) == jobs_before + 1


async def test_a_page_hashed_late_takes_its_copies_copies_with_it(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy never points at a page that is itself a copy, whichever page got its hash last."""
    failing(monkeypatch, 1, 2)
    await h.upload(text_pdf([LETTER, LETTER, LETTER]))
    assert set((await h.drain()).values()) == {"done"}
    monkeypatch.undo()
    await h.enqueue("process_pages")
    assert set((await h.drain()).values()) == {"done"}
    pages = {p["bundle_page_no"]: p for p in h.pages()}
    assert [pages[n]["duplicate_of_page_id"] for n in (1, 2, 3)] == [None, pages[1]["id"], pages[1]["id"]]


async def lose_hashes(h: Harness) -> None:
    h.admin.execute(
        "update app.pages set duplicate_of_page_id = null"
        " where bundle_id = (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )
    h.admin.execute(
        "update app.page_analysis set phash = null, minhash = null, duplicate_status = null,"
        " duplicate_checked_at = now() where bundle_id = (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )


async def sweep_once(h: Harness, worker_dsn: str) -> None:
    async with await psycopg.AsyncConnection.connect(worker_dsn, autocommit=True) as conn:
        await h.registry.sweeps[SWEEP](conn)


def comparisons(h: Harness) -> list[tuple[Any, str]]:
    return h.admin.execute(
        "select case_id, status from app.jobs where kind = 'compare_copies' and case_id = %s order by created_at",
        (h.case_id,),
    ).fetchall()


async def test_a_bundle_two_cases_share_is_compared_on_the_case_that_stored_its_pictures(
    h: Harness, seed: Seed, worker_dsn: str
) -> None:
    """A page's picture and words are sealed with the key of the case that read it, so only its job can open them."""
    await read(h)
    other = seed.case(seed.org(members={h.expert: "owner"}), h.expert, packs=LAUNCH.case_row())
    h.admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s),"
        " created_at = now() - interval '1 year' where id = %s",
        (h.case_id, other),
    )
    await lose_hashes(h)
    await sweep_once(h, worker_dsn)
    queued = h.admin.execute(
        "select case_id from app.jobs where kind = 'compare_copies' and case_id = any(%s)", ([h.case_id, other],)
    ).fetchall()
    assert queued == [(h.case_id,)]
    assert set((await h.drain()).values()) == {"done"}
    assert notes(h) == [(True, True, False), (True, True, True), (True, True, False)]


def fail(h: Harness, minutes_ago: int) -> None:
    """The comparison waiting now ends as a worker that does not know the kind ends it."""
    for change in (
        "status = 'running'",
        f"status = 'failed', error_code = 'unknown_kind', finished_at = now() - interval '{int(minutes_ago)} minutes'",
    ):
        h.admin.execute(
            f"update app.jobs set {change} where case_id = %s and kind = 'compare_copies'"  # noqa: S608
            " and status in ('queued', 'running')",
            (h.case_id,),
        )


async def test_a_comparison_that_did_not_finish_is_queued_again_but_not_for_ever(h: Harness, worker_dsn: str) -> None:
    """During a release an older worker fails the new kind, and the pages are already unmarked."""
    await read(h)
    await lose_hashes(h)
    await sweep_once(h, worker_dsn)
    fail(h, minutes_ago=0)
    await sweep_once(h, worker_dsn)
    assert len(comparisons(h)) == 1, "not at once: the older worker may still be there"
    h.admin.execute(
        "update app.jobs set finished_at = now() - interval '1 hour' where case_id = %s and kind = 'compare_copies'",
        (h.case_id,),
    )
    for _ in range(8):
        await sweep_once(h, worker_dsn)
        fail(h, minutes_ago=60)
    assert len(comparisons(h)) == 5, "given up after five"


async def test_a_job_hashes_only_the_pages_its_own_case_stored(h: Harness, seed: Seed, worker_dsn: str) -> None:
    """Two cases that each stored pages in one bundle: neither can open the other's files."""
    await read(h)
    other = seed.case(seed.org(members={h.expert: "owner"}), h.expert, packs=LAUNCH.case_row())
    h.admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (h.case_id, other),
    )
    h.admin.execute(  # page 3 as if the other case had read it
        "update app.pages set image_path = replace(image_path, %s, %s) where bundle_page_no = 3"
        " and bundle_id = (select bundle_id from app.cases where id = %s)",
        (str(h.case_id), str(other), h.case_id),
    )
    await lose_hashes(h)
    await sweep_once(h, worker_dsn)
    assert set((await h.drain()).values()) == {"done"}
    assert notes(h) == [(True, True, False), (True, True, True), (False, False, False)]
