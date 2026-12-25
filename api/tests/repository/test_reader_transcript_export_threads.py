"""The transcript export keeps the worker free: pictures come a few at a time, and the slow building and shrinking
run on threads, not on the event loop (whose heartbeat keeps the job from being taken for stalled, F6).

What must not change with it: page order, the "not available" line for a missing picture (F50), and that nothing is
stored once the case's key is destroyed.
"""

from __future__ import annotations

import asyncio
import io
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import psycopg
import pytest
from PIL import Image

from app.core.crypto import CaseCrypto, CaseKeyDestroyed, LocalKeyProvider
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.storage import CaseFileStorage, StorageError, case_prefix
from app.features.reader import transcript_docx, transcript_jobs, transcript_pdf
from tests.support.files import local_storage
from tests.support.seed import Seed
from tests.support.transcript_world import Spec, add_document, add_page

pytestmark = pytest.mark.anyio

AT_ONCE = 6
PAGES = 15  # more than two full rounds

Get = Callable[[str], Awaitable[bytes]]


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    """One connection only, so work that needs one while the job holds it cannot go on."""
    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def crypto() -> CaseCrypto:
    return CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture(autouse=True)
def services(monkeypatch: pytest.MonkeyPatch, storage: CaseFileStorage, crypto: CaseCrypto) -> None:
    monkeypatch.setattr(transcript_jobs.services, "storage", storage)
    monkeypatch.setattr(transcript_jobs.services, "crypto", crypto)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
def world(seed: Seed) -> dict[str, Any]:
    expert = seed.person()
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    return {"case": case, "expert": expert, "paths": {}}


async def add_pages(
    aconn: psycopg.AsyncConnection, crypto: CaseCrypto, storage: CaseFileStorage, world: dict[str, Any], count: int
) -> None:
    """Pages 1 to `count`; the picture of page n is 20 + n wide, so each can be told apart after shrinking."""
    case = world["case"]
    doc = await add_document(aconn, case)
    for number in range(1, count + 1):
        page = await add_page(aconn, crypto, case, doc, number, [Spec("zz_session", ("note",))] if number == 1 else [])
        out = io.BytesIO()
        Image.new("RGB", (20 + number, 10), "white").save(out, "JPEG")
        path = f"{case_prefix(case)}/pictures/{page.page_id}.jpg"
        await storage.put(path, await crypto.encrypt(aconn, case, out.getvalue(), purpose=path))
        await aconn.execute("update app.pages set image_path = %s where id = %s", (path, page.page_id))
        world["paths"][path] = number


def ctx(worker_db: Database, seed: Seed, world: dict[str, Any], kind: str = "export_transcript_pdf") -> JobContext:
    job = seed.job(world["case"], kind=kind, requested_by=world["expert"])
    return JobContext(worker_db, job, world["case"], kind, 1)


def on_picture(
    monkeypatch: pytest.MonkeyPatch,
    storage: CaseFileStorage,
    world: dict[str, Any],
    act: Callable[[int, Callable[[], Awaitable[bytes]]], Awaitable[bytes]],
) -> None:
    """Every read of a page picture goes through `act(page number, the real read)`."""
    real: Get = storage.get

    async def get(path: str) -> bytes:
        number = world["paths"].get(path)
        return await real(path) if number is None else await act(number, lambda: real(path))

    monkeypatch.setattr(storage, "get", get)


def capture(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, bytes | None]]:
    """The pictures the job hands the real PDF builder."""
    seen: list[tuple[int, bytes | None]] = []
    real = transcript_pdf.build_pdf

    def build_pdf(lay: Any, pictures: Any, **kw: Any) -> bytes:
        seen.extend(pictures)
        return real(lay, list(seen), **kw)

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    return seen


def width(picture: bytes) -> int:
    with Image.open(io.BytesIO(picture)) as im:
        return im.size[0]


async def stored(storage: CaseFileStorage, job: JobContext, fmt: str = "pdf") -> bool:
    try:
        await storage.get(transcript_jobs.transcript_path(job.case_id, job.job_id, fmt))
    except StorageError:
        return False
    return True


async def test_pictures_come_a_few_at_a_time_and_never_more_than_six_full_size_ones_are_held(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_pages(aconn, crypto, storage, world, PAGES)
    lock = threading.Lock()
    held = most = fetched = 0
    real_prepare = transcript_pdf.prepare_picture

    async def act(number: int, read: Callable[[], Awaitable[bytes]]) -> bytes:
        nonlocal held, most, fetched
        with lock:
            held, fetched = held + 1, fetched + 1
            most = max(most, held)
        await asyncio.sleep(0.02)
        return await read()

    def prepare(data: bytes | None) -> bytes | None:
        nonlocal held
        small = real_prepare(data)
        with lock:
            held -= 1  # from the first byte asked for until the full-size picture has been shrunk
        return small

    monkeypatch.setattr(transcript_pdf, "prepare_picture", prepare)
    on_picture(monkeypatch, storage, world, act)
    monkeypatch.setattr(transcript_pdf, "build_pdf", lambda *a, **kw: b"%PDF-")
    await transcript_jobs.export_transcript_pdf(ctx(worker_db, seed, world))
    assert (fetched, held) == (PAGES, 0)
    assert 1 < most <= AT_ONCE


async def test_pages_stay_in_order_however_the_pictures_arrive_and_a_missing_one_is_left_out(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_pages(aconn, crypto, storage, world, PAGES)
    await aconn.execute(
        "update app.pages set image_path = null where bundle_page_no = 9"
        " and bundle_id = (select bundle_id from app.cases where id = %s)",
        (world["case"],),
    )
    arrived: list[int] = []

    async def act(number: int, read: Callable[[], Awaitable[bytes]]) -> bytes:
        await asyncio.sleep(0.01 * (PAGES - number))  # the later the page, the sooner it comes
        if number == 4:
            raise StorageError("storage answered 404")
        data = await read()
        arrived.append(number)
        return data

    on_picture(monkeypatch, storage, world, act)
    seen = capture(monkeypatch)
    job = ctx(worker_db, seed, world)
    await transcript_jobs.export_transcript_pdf(job)
    assert arrived != sorted(arrived)  # they did come out of order
    assert [n for n, _ in seen] == list(range(1, PAGES + 1))
    assert [n for n, data in seen if data is None] == [4, 9]
    assert all(width(data) == 20 + n for n, data in seen if data is not None)  # each page has its own picture
    assert await stored(storage, job)


async def test_the_slow_work_runs_off_the_event_loop(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_pages(aconn, crypto, storage, world, 2)
    threads: dict[str, set[int]] = {}

    def note(module: Any, name: str) -> None:
        real = getattr(module, name)

        def noted(*a: Any, **kw: Any) -> Any:
            threads.setdefault(f"{module.__name__}.{name}", set()).add(threading.get_ident())
            return real(*a, **kw)

        monkeypatch.setattr(module, name, noted)

    note(transcript_pdf, "prepare_picture")
    note(transcript_pdf, "build_pdf")
    note(transcript_docx, "build")
    await transcript_jobs.export_transcript_pdf(ctx(worker_db, seed, world))
    await transcript_jobs.export_transcript(ctx(worker_db, seed, world, "export_transcript"))
    assert len(threads) == 3
    assert [name for name, ids in threads.items() if threading.get_ident() in ids] == []


async def test_no_connection_is_held_while_pictures_are_fetched(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pictures share no connection: the pool's only one is free while they come."""
    await add_pages(aconn, crypto, storage, world, 3)
    free: list[int] = []

    async def act(number: int, read: Callable[[], Awaitable[bytes]]) -> bytes:
        async with asyncio.timeout(1), worker_db.job(world["case"]) as conn:
            await conn.execute("select 1")
            free.append(number)
        return await read()

    on_picture(monkeypatch, storage, world, act)
    await transcript_jobs.export_transcript_pdf(ctx(worker_db, seed, world))
    assert sorted(free) == [1, 2, 3]


async def test_nothing_is_stored_when_the_key_is_destroyed_while_the_file_is_built(
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_pages(aconn, crypto, storage, world, 1)

    def build_pdf(*a: Any, **kw: Any) -> bytes:
        admin.execute(
            "update app.case_keys set destroyed_at = now(), wrapped_key = null where case_id = %s", (world["case"],)
        )
        return b"%PDF-"

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    job = ctx(worker_db, seed, world)
    with pytest.raises(CaseKeyDestroyed):
        await transcript_jobs.export_transcript_pdf(job)
    assert not await stored(storage, job)


class Stopped(BaseException):
    """Not an `Exception`, so it is not taken for one missing picture."""


@pytest.mark.parametrize("how", ["cancelled", "error"])
async def test_a_stop_ends_every_picture_under_way_before_the_job_ends(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    await add_pages(aconn, crypto, storage, world, PAGES)
    started: set[int] = set()
    ended: set[int] = set()
    under_way = asyncio.Event()

    async def act(number: int, read: Callable[[], Awaitable[bytes]]) -> bytes:
        started.add(number)
        if len(started) == AT_ONCE:
            under_way.set()
            if how == "error":
                started.discard(number)
                raise Stopped
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.01)  # a sibling that takes a moment to end is waited for
            ended.add(number)
        return await read()

    on_picture(monkeypatch, storage, world, act)
    job = ctx(worker_db, seed, world)
    task = asyncio.create_task(transcript_jobs.export_transcript_pdf(job))
    try:
        await asyncio.wait_for(under_way.wait(), 5)
    finally:
        if how == "cancelled" or not under_way.is_set():
            task.cancel()
        result = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(result, asyncio.CancelledError if how == "cancelled" else BaseExceptionGroup)
    assert started and ended == started
    assert not await stored(storage, job)


async def test_two_pdf_copies_are_never_built_at_the_same_moment(
    worker_dsn: str,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The PDF library shares its fonts (and their read position) between files, so builds take turns."""
    await add_pages(aconn, crypto, storage, world, 1)
    lock = threading.Lock()
    building = most = built = 0

    def build_pdf(*a: Any, **kw: Any) -> bytes:
        nonlocal building, most, built
        with lock:
            building += 1
            most = max(most, building)
        time.sleep(0.05)
        with lock:
            building, built = building - 1, built + 1
        return b"%PDF-"

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    database = Database(worker_dsn, max_size=3)
    await database.open()
    try:
        jobs = [ctx(database, seed, world) for _ in range(3)]
        await asyncio.gather(*(transcript_jobs.export_transcript_pdf(job) for job in jobs))
    finally:
        await database.close()
    assert (built, most) == (3, 1)
    assert [await stored(storage, job) for job in jobs] == [True] * 3


async def test_a_cancelled_build_that_was_waiting_its_turn_is_never_built(monkeypatch: pytest.MonkeyPatch) -> None:
    started, release = threading.Event(), threading.Event()
    built: list[str] = []

    def build_pdf(name: str, **kw: Any) -> bytes:
        built.append(name)
        if name == "first":
            started.set()
            release.wait(10)
        return name.encode()

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    first = asyncio.create_task(transcript_jobs._build_pdf("first"))
    assert await asyncio.to_thread(started.wait, 5)
    waiting = asyncio.create_task(transcript_jobs._build_pdf("waiting"))
    await asyncio.sleep(0.05)
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    release.set()
    assert await first == b"first"
    assert await asyncio.wait_for(transcript_jobs._build_pdf("next"), 5) == b"next"
    assert built == ["first", "next"]


async def test_a_cancelled_build_under_way_is_told_to_stop_and_the_next_one_goes_ahead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started, ended = threading.Event(), threading.Event()
    told: list[bool] = []

    def build_pdf(name: str, *, stopped: Callable[[], bool] = lambda: False) -> bytes:
        if name == "first":
            started.set()
            until = time.monotonic() + 3
            while not stopped() and time.monotonic() < until:
                time.sleep(0.01)
            told.append(stopped())
            ended.set()
        return name.encode()

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    first = asyncio.create_task(transcript_jobs._build_pdf("first"))
    assert await asyncio.to_thread(started.wait, 5)
    first.cancel()
    assert isinstance((await asyncio.gather(first, return_exceptions=True))[0], asyncio.CancelledError)
    assert await asyncio.wait_for(transcript_jobs._build_pdf("next"), 5) == b"next"
    assert await asyncio.to_thread(ended.wait, 5) and told == [True]


async def test_builds_run_on_one_thread_of_their_own(monkeypatch: pytest.MonkeyPatch) -> None:
    names: list[str] = []

    def build_pdf(**kw: Any) -> bytes:
        names.append(threading.current_thread().name)
        return b""

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    for _ in range(3):
        await transcript_jobs._build_pdf()
    assert len(set(names)) == 1 and names[0].startswith("transcript-pdf")


async def test_the_real_builder_stops_when_told_to(
    worker_db: Database,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    storage: CaseFileStorage,
    seed: Seed,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_pages(aconn, crypto, storage, world, 1)
    real = transcript_pdf.build_pdf
    outcomes: list[str] = []

    def build_pdf(*a: Any, **kw: Any) -> bytes:
        kw["stopped"] = lambda: True
        try:
            return real(*a, **kw)
        except transcript_pdf.BuildStopped:
            outcomes.append("stopped")
            raise

    monkeypatch.setattr(transcript_pdf, "build_pdf", build_pdf)
    with pytest.raises(Exception):  # noqa: B017, PT011
        await transcript_jobs.export_transcript_pdf(ctx(worker_db, seed, world))
    assert outcomes == ["stopped"]
