"""P2a: one pass from scan to page files (`PIPELINE_PROGRESSIVE_READY`, ADR 0050)."""

from __future__ import annotations

import asyncio
import io
import os
import sys
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from email.message import EmailMessage
from typing import Any

import psycopg
import pytest

from app.core import sandbox
from app.core.db import Database
from app.core.scan import RecordedScanner, ScanOverLimits, ScanResult
from app.core.storage import CaseFileStorage
from app.features.pipeline import ingest, service, wiring
from tests.repository.test_pipeline_support import Harness, eicar, harness, text_pdf
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def lines(n: int, word: str = "page") -> list[list[str]]:
    return [[f"Synthetic {word} {i}"] for i in range(1, n + 1)]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "1")


@pytest.fixture
async def h(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> AsyncIterator[Harness]:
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
    ) as running:
        yield running


async def cut_only(h: Harness) -> None:
    """Run the jobs with the model and word steps switched off: this package ends at the page files."""
    await h.drain()


@pytest.fixture(autouse=True)
def only_split(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    for name in ("_read_words", "_sort", "_duplicates", "_missing_step", "_embed"):
        monkeypatch.setattr(service, name, nothing)


def processing_state(h: Harness) -> str | None:
    row = h.admin.execute("select processing_state from app.cases where id = %s", (h.case_id,)).fetchone()
    assert row is not None
    return None if row[0] is None else str(row[0])


def scans(h: Harness) -> list[dict[str, Any]]:
    cur = h.admin.cursor(row_factory=psycopg.rows.dict_row)
    return cur.execute(
        "select d.filename, d.unreadable_reason, s.* from app.documents d"
        " left join app.document_scans s on s.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) order by d.created_at, d.filename",
        (h.case_id,),
    ).fetchall()


async def stored_files(h: Harness) -> set[str]:
    return set(await h.storage.list_recursive(f"cases/{h.case_id}/pages"))


def files_of(h: Harness, pages: list[dict[str, Any]]) -> set[str]:
    from app.features.pipeline import paths

    return {
        f(h.case_id, p["id"])
        for p in pages
        for f in (paths.page_pdf_path, paths.page_image_path, paths.thumbnail_path)
    }


class Scanner(RecordedScanner):
    """The stand-in, remembering that it was asked and what it said, and able to refuse on size."""

    def __init__(self, log: list[str], over: bool = False) -> None:
        self.log, self.over = log, over

    async def scan(self, chunks: Any) -> ScanResult:
        if self.over:
            async for _ in chunks:
                pass
            raise ScanOverLimits("over the limit")
        result = await super().scan(chunks)
        self.log.append(f"verdict:{result.clean}")
        return result


def spy_parser(monkeypatch: pytest.MonkeyPatch, log: list[str]) -> None:
    real = sandbox.run

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        log.append(f"parse:{fn.__name__}")
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(sandbox, "run", run)


# --- the flag ---------------------------------------------------------------------------------------


async def test_with_the_flag_off_pages_are_made_as_today_and_no_processing_state_is_set(h: Harness) -> None:
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert processing_state(h) is None
    assert [p["bundle_page_no"] for p in h.pages()] == [1, 2, 3]
    assert [s["sha256"] for s in scans(h)] == [None]


async def test_with_the_flag_on_every_page_is_stored_and_the_case_says_pages_are_available(
    h: Harness, flag: None
) -> None:
    data = text_pdf(lines(5))
    await h.upload(data)
    await cut_only(h)
    pages = h.pages()
    assert [p["bundle_page_no"] for p in pages] == [1, 2, 3, 4, 5]
    assert {p["state"] for p in pages} == {"cut"}
    assert all(p["image_path"] and p["content_sha256"] for p in pages)
    assert await stored_files(h) == files_of(h, pages)
    assert processing_state(h) == "pages_available"
    (scan,) = scans(h)
    assert scan["clean"] and scan["split_at"] is not None and scan["size_bytes"] == len(data)
    number = h.admin.execute("select max(number) from app.processing_revisions where case_id = %s", (h.case_id,))
    latest = number.fetchone()
    assert latest is not None and latest[0] >= 1
    timing = h.admin.execute(
        "select first_page_ms, last_page_ms from app.stage_timings where case_id = %s and stage = 'split'",
        (h.case_id,),
    ).fetchone()
    assert timing is not None and 0 <= timing[0] <= timing[1]


# --- the scan barrier -------------------------------------------------------------------------------


async def test_the_parser_is_not_called_before_a_clean_verdict(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    spy_parser(monkeypatch, log)
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    assert log[0] == "verdict:True"
    assert any(entry.startswith("parse:") for entry in log)


async def test_the_parser_is_never_called_after_a_bad_verdict(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    spy_parser(monkeypatch, log)
    await h.upload(text_pdf(lines(2)) + eicar())
    await cut_only(h)
    assert log == ["verdict:False"]
    assert h.pages() == []


# --- the same bytes ---------------------------------------------------------------------------------


def alter_reads(monkeypatch: pytest.MonkeyPatch, change: Any) -> list[int]:
    """`change(read_number, chunk)` for every read of a stored document, numbered from 1."""
    real = ingest.stored_chunks
    reads: list[int] = []

    async def chunks(*args: Any, **kwargs: Any) -> AsyncIterator[bytes]:
        reads.append(len(reads) + 1)
        n = reads[-1]
        async for chunk in real(*args, **kwargs):
            yield change(n, chunk)

    monkeypatch.setattr(ingest, "stored_chunks", chunks)
    return reads


@pytest.mark.parametrize("change", [lambda c: c + b" ", lambda c: c[:-10]], ids=["changed", "truncated"])
async def test_a_file_that_differs_when_read_again_is_refused_after_one_new_scan(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch, change: Any
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    alter_reads(monkeypatch, lambda n, c: change(c) if n > 1 else c)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert h.pages() == []
    assert [s["unreadable_reason"] for s in scans(h)] == ["altered"]
    assert len(log) == 2


async def test_one_bad_read_is_scanned_again_and_the_pages_are_made(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    alter_reads(monkeypatch, lambda n, c: c + b" " if n == 2 else c)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert len(h.pages()) == 3
    assert len(log) == 2


# --- not clean --------------------------------------------------------------------------------------


def zipped(members: dict[str, bytes], *, encrypted: bool = False) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    raw = bytearray(out.getvalue())
    if encrypted:  # set the "encrypted" bit in every local header and directory entry
        for mark, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            found = raw.find(mark)
            while found >= 0:
                raw[found + at] |= 1
                found = raw.find(mark, found + 4)
    return bytes(raw)


def emailed(name: str, data: bytes) -> bytes:
    message = EmailMessage()
    message["Subject"] = "Synthetic"
    message.set_content("Synthetic body")
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return message.as_bytes()


async def test_an_encrypted_archive_is_not_clean_and_is_not_opened(h: Harness, flag: None) -> None:
    await h.upload(zipped({"a.pdf": text_pdf(lines(1))}, encrypted=True), filename="records.zip")
    await cut_only(h)
    assert h.pages() == []
    assert [(s["clean"], s["signature"]) for s in scans(h)] == [(False, "Encrypted-Archive")]


async def test_an_archive_over_the_limits_is_not_clean(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    monkeypatch.setattr(service, "LIMITS", replace(service.LIMITS, max_members=1))
    await h.upload(zipped({"a.pdf": text_pdf(lines(1)), "b.pdf": text_pdf(lines(1, "b"))}), filename="records.zip")
    await cut_only(h)
    assert h.pages() == []
    assert [(s["clean"], s["signature"]) for s in scans(h)] == [(False, "Archive-Over-Limits")]


async def test_a_file_over_the_scanners_limits_is_not_clean(h: Harness, flag: None) -> None:
    wiring.current().scanner = Scanner([], over=True)
    await h.upload(text_pdf(lines(1)))
    await cut_only(h)
    assert h.pages() == []
    assert [(s["clean"], s["signature"]) for s in scans(h)] == [(False, "Scanner-Limit-Exceeded")]


async def test_an_unsupported_attachment_is_not_clean_and_is_still_listed(h: Harness, flag: None) -> None:
    await h.upload(emailed("thing.bin", b"\x00\x01synthetic"), filename="note.eml")
    await cut_only(h)
    found = {s["filename"]: (s["clean"], s["signature"]) for s in scans(h)}
    assert found["thing.bin"] == (False, "Unsupported-Attachment")
    listed = h.admin.execute("select count(*) from app.exhibits e join app.documents d on d.id = e.document_id"
                             " where d.filename = 'thing.bin' and d.bundle_id ="
                             " (select bundle_id from app.cases where id = %s)", (h.case_id,))  # fmt: skip
    assert (listed.fetchone() or [0])[0] == 1


async def test_a_nested_file_is_scanned_on_its_own_before_it_is_opened(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    bad = text_pdf(lines(1)) + eicar()
    await h.upload(zipped({"a.pdf": bad, "b.pdf": text_pdf(lines(2, "b"))}), filename="records.zip")
    await cut_only(h)
    found = {s["filename"]: s["clean"] for s in scans(h)}
    assert found["a.pdf"] is False and found["b.pdf"] is True
    assert len(h.pages()) == 2


# --- memory -----------------------------------------------------------------------------------------


async def test_a_file_over_the_memory_limit_is_not_buffered_while_scanned_and_is_read_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = text_pdf(lines(3))
    budget = ingest.Budget(len(data) - 1)
    monkeypatch.setattr(ingest, "_budget", budget)
    reads = alter_reads(monkeypatch, lambda n, c: c)
    await h.upload(data)
    await cut_only(h)
    assert len(h.pages()) == 3
    assert len(reads) >= 2
    assert budget.used == 0


async def test_a_file_within_the_limit_is_read_once(h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch) -> None:
    budget = ingest.Budget(10_000_000)
    monkeypatch.setattr(ingest, "_budget", budget)
    reads = alter_reads(monkeypatch, lambda n, c: c)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert len(h.pages()) == 3 and reads == [1]
    assert budget.used == 0 and budget.peak > 0


# --- order, restart, failure ------------------------------------------------------------------------


class Gate:
    """The real storage, with a hook run before each file is written."""

    def __init__(self, inner: CaseFileStorage, before: Any) -> None:
        self.inner, self.before = inner, before

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def put(self, path: str, data: bytes) -> None:
        await self.before(path)
        await self.inner.put(path, data)


async def test_numbers_do_not_depend_on_which_window_finishes_first(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "WINDOW", 2)
    first = uuid.uuid4()
    seen: list[str] = []

    async def slow_first(path: str) -> None:
        if "/pages/" in path:
            seen.append(path)
            if len(seen) <= 2:
                await asyncio.sleep(0.5)

    wiring.current().storage = Gate(h.storage, slow_first)
    first = await h.upload(text_pdf(lines(5)))
    second = await h.upload(text_pdf(lines(3, "later")), filename="b.pdf")
    await cut_only(h)
    got = [(p["document_id"], p["source_page_index"], p["bundle_page_no"]) for p in h.pages()]
    assert got == [(first, i, i + 1) for i in range(5)] + [(second, i, i + 6) for i in range(3)]


async def test_a_job_killed_between_windows_carries_on_and_makes_the_same_pages(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "WINDOW", 2)
    monkeypatch.setattr(ingest, "WINDOWS_IN_FLIGHT", 1)
    written: list[str] = []
    killed: list[int] = []

    async def die_once(path: str) -> None:
        if "/pages/" in path:
            if len(written) == 13 and not killed:  # part way through window 3 of 4
                killed.append(1)
                raise RuntimeError("killed")
            written.append(path)

    wiring.current().storage = Gate(h.storage, die_once)
    await h.upload(text_pdf(lines(8)))
    assert set((await h.drain()).values()) == {"done"}
    assert killed
    pages = h.pages()
    assert [(p["source_page_index"], p["bundle_page_no"]) for p in pages] == [(i, i + 1) for i in range(8)]
    assert await stored_files(h) == files_of(h, pages)


async def test_a_page_that_cannot_be_drawn_is_failed_and_the_others_are_made(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ingest.draw
    calls: list[int] = []

    async def draw(page_pdf: bytes) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise sandbox.SandboxError("crashed")
        return await real(page_pdf)

    monkeypatch.setattr(ingest, "draw", draw)
    await h.upload(text_pdf(lines(4)))
    await cut_only(h)
    pages = h.pages()
    assert sorted(p["state"] for p in pages) == ["cut", "cut", "cut", "failed"]
    (lost,) = [p for p in pages if p["state"] == "failed"]
    assert lost["state_reason"] == "ocr_failed" and lost["unreadable"] and lost["image_path"] is None


# --- open early -------------------------------------------------------------------------------------


async def test_the_first_page_opens_while_later_pages_are_still_being_cut(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch, client_for: ClientFor, seed: Seed
) -> None:
    monkeypatch.setattr(ingest, "WINDOW", 1)
    monkeypatch.setattr(ingest, "WINDOWS_IN_FLIGHT", 1)
    written: list[str] = []
    blocked, release = asyncio.Event(), asyncio.Event()

    async def hold_second(path: str) -> None:
        if "/pages/" in path:
            written.append(path)
            if len(written) > 3:
                blocked.set()
                await release.wait()

    wiring.current().storage = Gate(h.storage, hold_second)
    await h.upload(text_pdf(lines(3)))
    running = asyncio.create_task(h.drain())
    try:
        await asyncio.wait_for(blocked.wait(), 60)
        assert len(h.pages()) == 1
        assert processing_state(h) == "pages_available"
        image = f"/v1/cases/{h.case_id}/pages/1/image"
        assert (await h.client.get(image)).status_code == 200
        stranger = await client_for(seed.person())
        assert (await stranger.get(image)).status_code == 404
    finally:
        release.set()
        await running
    assert len(h.pages()) == 3


# --- nothing at rest --------------------------------------------------------------------------------

_writes: list[str] | None = None


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if _writes is None or event != "open":
        return
    path, _, flags = args
    if isinstance(path, (str, bytes)) and flags & (os.O_WRONLY | os.O_RDWR):
        name = os.fsdecode(path)
        if name != os.devnull and "__pycache__" not in name:
            _writes.append(name)


sys.addaudithook(_audit)


@pytest.fixture
def writes() -> Iterator[list[str]]:
    global _writes
    _writes = []
    try:
        yield _writes
    finally:
        _writes = None


async def test_nothing_is_written_to_disk(h: Harness, flag: None, writes: list[str]) -> None:
    await h.upload(text_pdf(lines(3)))
    await h.upload(emailed("a.pdf", text_pdf(lines(2, "att"))), filename="note.eml")
    writes.clear()
    await cut_only(h)
    assert len(h.pages()) >= 5
    assert writes == []
