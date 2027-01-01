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
from app.features.pipeline import ingest, paths, repo, service, wiring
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
    return {
        f(h.case_id, p["id"]) for p in pages for f in (paths.page_pdf_path, paths.page_image_path, paths.thumbnail_path)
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
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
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


async def test_an_archive_over_the_limits_is_not_clean(h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch) -> None:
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


async def test_an_unsupported_attachment_is_not_blocked_for_safety_and_is_still_listed(h: Harness, flag: None) -> None:
    await h.upload(emailed("thing.bin", b"\x00\x01synthetic"), filename="note.eml")
    await cut_only(h)
    found = {s["filename"]: (s["clean"], s["signature"]) for s in scans(h)}
    assert found["thing.bin"] == (True, "Unsupported-Attachment")  # its own reason; the scanner found nothing
    assert audited(h, "document.infected") == 0
    assert [s["unreadable_reason"] for s in scans(h)] == [None, None]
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
    assert budget.used == 0 and budget.peak <= budget.limit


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
    later_window = asyncio.Event()
    held: list[str] = []

    async def hold_the_first_window(path: str) -> None:
        if "/pages/" not in path:
            return
        if str(uuid.uuid5(first, "2")) in path:
            later_window.set()
        elif str(uuid.uuid5(first, "0")) in path:
            await asyncio.wait_for(later_window.wait(), 60)
            held.append(path)

    wiring.current().storage = Gate(h.storage, hold_the_first_window)
    first = await h.upload(text_pdf(lines(5)))
    second = await h.upload(text_pdf(lines(3, "later")), filename="b.pdf")
    await cut_only(h)
    assert held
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

    data = text_pdf(lines(8))
    unbroken = await h.upload(data)
    await cut_only(h)
    wiring.current().storage = Gate(h.storage, die_once)
    broken = await h.upload(data, filename="again.pdf")
    assert set((await h.drain()).values()) == {"done"}
    assert killed
    pages = h.pages()
    one, two = pages[:8], pages[8:]
    for document, made, first_no in ((unbroken, one, 1), (broken, two, 9)):
        assert [p["id"] for p in made] == [uuid.uuid5(document, str(i)) for i in range(8)]
        assert [p["bundle_page_no"] for p in made] == list(range(first_no, first_no + 8))
    assert [p["content_sha256"] for p in one] == [p["content_sha256"] for p in two]
    assert await stored_files(h) == files_of(h, pages)


async def test_a_page_that_cannot_be_drawn_is_failed_and_the_others_are_made(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ingest.draw
    calls: list[int] = []

    async def draw(page_pdf: bytes, rotation: int) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise sandbox.SandboxError("crashed")
        return await real(page_pdf, rotation)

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


async def test_every_streamed_page_has_its_picture_version_as_soon_as_it_is_stored(h: Harness, flag: None) -> None:
    await h.upload(text_pdf(lines(3)))
    await h.drain()
    rows = h.admin.execute(
        "select p.bundle_page_no, count(v.id), bool_and(v.picture_sha256 is not null)"
        " from app.pages p left join app.page_source_versions v on v.page_id = p.id and v.superseded_at is null"
        " join app.cases c on c.bundle_id = p.bundle_id where c.id = %s group by p.bundle_page_no order by 1",
        (h.case_id,),
    ).fetchall()
    assert [tuple(r) for r in rows] == [(n, 1, True) for n in (1, 2, 3)]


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


@pytest.mark.skipif(not hasattr(os, "memfd_create"), reason="memory files are Linux only")
async def test_nothing_is_written_to_disk(
    h: Harness, flag: None, writes: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sees this process only: what the sandbox children write is not seen here. The children are handed a memory
    file, never a scratch path."""
    given: list[str] = []
    real = sandbox.run

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if fn.__name__ in ("count_pages", "declared_pages", "cut_pages"):
            given.append(str(args[0]))
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(sandbox, "run", run)
    await h.upload(text_pdf(lines(3)))
    await h.upload(emailed("a.pdf", text_pdf(lines(2, "att"))), filename="note.eml")
    writes.clear()
    await cut_only(h)
    assert len(h.pages()) >= 5
    assert writes == []
    assert given and all(path.startswith("/proc/") for path in given)


# --- review findings (P2a fixes) --------------------------------------------------------------------


def audited(h: Harness, action: str) -> int:
    row = h.admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = %s", (h.case_id, action)
    ).fetchone()
    return int(row[0]) if row else 0


def job_codes(h: Harness) -> list[str | None]:
    ids = h.job_ids()
    rows = h.admin.execute("select error_code from app.jobs where id = any(%s) and status = 'paused'", (ids,))
    return [r[0] for r in rows.fetchall()]


def die_at(h: Harness, put_number: int, then: Any = None) -> list[int]:
    """The storage write of page file `put_number` fails once (the job is retried); `then()` runs as it does."""
    written: list[str] = []
    killed: list[int] = []

    async def die_once(path: str) -> None:
        if "/pages/" in path:
            if len(written) == put_number - 1 and not killed:
                killed.append(1)
                if then is not None:
                    then()
                raise RuntimeError("killed")
            written.append(path)

    wiring.current().storage = Gate(h.storage, die_once)
    return killed


def one_window_at_a_time(monkeypatch: pytest.MonkeyPatch, size: int = 2) -> None:
    monkeypatch.setattr(ingest, "WINDOW", size)
    monkeypatch.setattr(ingest, "WINDOWS_IN_FLIGHT", 1)


def lose_image(h: Harness, page_no: int) -> None:
    h.admin.execute(
        "update app.pages set image_path = null where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s",
        (h.case_id, page_no),
    )


async def run_again(h: Harness) -> None:
    await h.enqueue("process_bundle")
    await cut_only(h)


async def test_a_file_altered_after_numbering_is_listed_and_its_numbers_are_not_reused(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    altered: list[int] = []
    die_at(h, 1, then=lambda: altered.append(1))
    alter_reads(monkeypatch, lambda n, c: c + b" " if altered else c)
    await h.upload(text_pdf(lines(3)))
    assert set((await h.drain()).values()) == {"done"}
    assert h.pages() == []
    (scan,) = scans(h)
    assert scan["unreadable_reason"] == "altered" and scan["split_at"] is not None
    altered.clear()
    await h.upload(text_pdf(lines(2, "b")), filename="b.pdf")
    await cut_only(h)
    assert [p["bundle_page_no"] for p in h.pages()] == [4, 5]


async def test_reserved_numbers_count_towards_the_bundle_page_limit(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    monkeypatch.setattr(service, "LIMITS", replace(service.LIMITS, max_bundle_pages=4))
    await h.upload(text_pdf(lines(3)))
    await h.upload(text_pdf(lines(3, "b")), filename="b.pdf")
    await cut_only(h)
    assert len(h.pages()) == 3
    assert sorted(str(s["unreadable_reason"]) for s in scans(h)) == ["None", "too_many_pages"]


async def test_drawing_one_page_again_does_not_change_the_cases_state(h: Harness, flag: None) -> None:
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    h.admin.execute("update app.cases set processing_state = 'checking' where id = %s", (h.case_id,))
    lose_image(h, 1)
    await run_again(h)
    assert h.pages()[0]["image_path"] is not None
    assert processing_state(h) == "checking"


async def test_a_new_file_never_moves_the_state_backwards(h: Harness, flag: None) -> None:
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    h.admin.execute("update app.cases set processing_state = 'checking' where id = %s", (h.case_id,))
    await h.upload(text_pdf(lines(1, "b")), filename="b.pdf", append=True)
    await cut_only(h)
    assert len(h.pages()) == 3 and processing_state(h) == "checking"


async def test_a_case_processed_before_the_flag_never_gets_a_state(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "1")
    lose_image(h, 1)
    await run_again(h)
    await h.upload(text_pdf(lines(1, "b")), filename="b.pdf", append=True)
    await cut_only(h)
    assert len(h.pages()) == 3 and processing_state(h) is None


async def test_turning_the_flag_off_part_way_still_finishes_through_the_one_pass(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_window_at_a_time(monkeypatch)
    killed = die_at(h, 7, then=lambda: monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "0"))
    await h.upload(text_pdf(lines(6)))
    assert set((await h.drain()).values()) == {"done"}
    assert killed
    pages = h.pages()
    assert [(p["source_page_index"], p["bundle_page_no"]) for p in pages] == [(i, i + 1) for i in range(6)]


async def test_a_record_left_unscanned_is_scanned_and_cut_after_the_flag_is_turned_off(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ingest.leave_records

    async def leave_then_turn_off(*args: Any) -> Any:
        left = await real(*args)
        monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "0")
        return left

    monkeypatch.setattr(ingest, "leave_records", leave_then_turn_off)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert len(h.pages()) == 3
    assert [s["clean"] for s in scans(h)] == [True]


async def test_one_page_of_a_file_has_one_row(h: Harness, flag: None) -> None:
    await h.upload(text_pdf(lines(1)))
    await cut_only(h)
    with pytest.raises(psycopg.errors.UniqueViolation):
        h.admin.execute(
            "insert into app.pages (bundle_id, document_id, bundle_page_no, source_page_index)"
            " select bundle_id, document_id, 999, source_page_index from app.pages where bundle_id ="
            " (select bundle_id from app.cases where id = %s)",
            (h.case_id,),
        )


async def test_stop_while_cutting_pauses_the_job_and_it_finishes_when_run_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_window_at_a_time(monkeypatch)

    async def asked(conn: Any, job_id: uuid.UUID) -> bool:
        cur = await conn.execute("select exists (select 1 from app.pages)")
        row = await cur.fetchone()
        return bool(row and row[0])

    with monkeypatch.context() as stopping:
        stopping.setattr(repo, "cancel_requested", asked)
        await h.upload(text_pdf(lines(6)))
        await cut_only(h)
    assert job_codes(h) == ["cancelled"]
    assert 0 < len(h.pages()) < 6
    await run_again(h)
    assert [p["bundle_page_no"] for p in h.pages()] == [1, 2, 3, 4, 5, 6]


async def test_stop_is_heard_before_a_file_is_scanned(h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)

    async def asked(conn: Any, job_id: uuid.UUID) -> bool:
        return True

    monkeypatch.setattr(repo, "cancel_requested", asked)
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    assert job_codes(h) == ["cancelled"] and log == []


async def test_a_file_with_no_scanned_size_is_charged_its_stored_size(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = text_pdf(lines(3))
    budget = ingest.Budget(10_000_000)
    monkeypatch.setattr(ingest, "_budget", budget)

    def forget() -> None:
        h.admin.execute(
            "update app.document_scans set size_bytes = null where bundle_id ="
            " (select bundle_id from app.cases where id = %s)",
            (h.case_id,),
        )
        budget.peak = 0

    die_at(h, 1, then=forget)
    await h.upload(data)
    await cut_only(h)
    assert len(h.pages()) == 3
    assert budget.peak >= len(data) and budget.used == 0


async def test_a_file_that_is_not_a_pdf_is_charged_for_its_second_copy(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = emailed("a.pdf", text_pdf(lines(2, "att")))
    budget = ingest.Budget(10_000_000)
    monkeypatch.setattr(ingest, "_budget", budget)
    await h.upload(data, filename="note.eml")
    await cut_only(h)
    assert budget.peak >= 2 * len(data) and budget.used == 0


async def test_a_mismatch_gives_the_memory_back_before_scanning_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget = ingest.Budget(10_000_000)
    monkeypatch.setattr(ingest, "_budget", budget)
    held_at_scan: list[int] = []

    class Watching(RecordedScanner):
        async def scan(self, chunks: Any) -> ScanResult:
            held_at_scan.append(budget.used)
            return await super().scan(chunks)

    wiring.current().scanner = Watching()
    altered: list[int] = []
    die_at(h, 1, then=lambda: altered.append(1))
    alter_reads(monkeypatch, lambda n, c: c + b" " if altered else c)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert held_at_scan == [0, 0] and budget.used == 0


async def test_a_virus_found_by_the_second_scan_blocks_the_file_and_hides_its_pages(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    one_window_at_a_time(monkeypatch)
    infected: list[int] = []
    die_at(h, 7, then=lambda: infected.append(1))
    alter_reads(monkeypatch, lambda n, c: c + eicar() if infected else c)
    await h.upload(text_pdf(lines(4)))
    assert set((await h.drain()).values()) == {"done"}
    (scan,) = scans(h)
    assert not scan["clean"] and scan["signature"] and scan["unreadable_reason"] is None
    assert audited(h, "document.infected") == 1
    pages = h.pages()
    assert pages and all(p["quarantined"] for p in pages)
    assert (await h.client.get(f"/v1/cases/{h.case_id}/pages/1/image")).status_code == 404


async def test_a_file_found_inside_another_has_an_id_from_its_parent_and_place(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = repo.add_part
    failed: list[int] = []

    async def add_part(*args: Any, **kwargs: Any) -> bool:
        if not failed:
            failed.append(1)
            raise RuntimeError("killed")
        return await real(*args, **kwargs)

    monkeypatch.setattr(repo, "add_part", add_part)
    members = {"a.pdf": text_pdf(lines(1)), "b.pdf": text_pdf(lines(1, "b"))}
    parent = await h.upload(zipped(members), filename="records.zip")
    assert set((await h.drain()).values()) == {"done"}
    rows = h.admin.execute(
        "select part_no, document_id from app.document_parts where parent_document_id = %s order by part_no", (parent,)
    ).fetchall()
    assert failed and rows == [(n, uuid.uuid5(parent, str(n))) for n in (1, 2)]
    stored = await h.storage.list_recursive(f"cases/{h.case_id}")
    for n in (1, 2):
        path = f"{paths.part_prefix(h.case_id, uuid.uuid5(parent, str(n)))}/file"
        assert path in stored


async def test_a_page_that_failed_to_draw_is_cut_when_drawn_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ingest.draw
    calls: list[int] = []

    async def draw(page_pdf: bytes, rotation: int) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise sandbox.SandboxError("crashed")
        return await real(page_pdf, rotation)

    monkeypatch.setattr(ingest, "draw", draw)
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    assert sorted(p["state"] for p in h.pages()) == ["cut", "failed"]
    await run_again(h)
    assert [(p["state"], p["state_reason"]) for p in h.pages()] == [("cut", None)] * 2
    assert all(p["image_path"] for p in h.pages())


def split_rows(h: Harness) -> list[tuple[int | None, int | None]]:
    return h.admin.execute(
        "select first_page_ms, last_page_ms from app.stage_timings where case_id = %s and stage = 'split'"
        " order by started_at",
        (h.case_id,),
    ).fetchall()


async def test_the_page_clock_starts_before_the_scan(h: Harness, flag: None) -> None:
    class Slow(RecordedScanner):
        async def scan(self, chunks: Any) -> ScanResult:
            await asyncio.sleep(0.5)
            return await super().scan(chunks)

    wiring.current().scanner = Slow()
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    ((first, _),) = split_rows(h)
    assert first is not None and first >= 500


async def test_after_a_restart_the_first_pages_time_is_kept(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_window_at_a_time(monkeypatch)
    die_at(h, 7)
    await h.upload(text_pdf(lines(4)))
    await cut_only(h)
    (before, _), (first, last) = split_rows(h)
    assert before is not None and first == before
    assert last is not None and last >= first


async def test_a_file_is_scanned_while_another_case_is_splitting(h: Harness, flag: None) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    await h.upload(text_pdf(lines(2)))
    async with service._splits():  # another case's split
        running = asyncio.create_task(h.drain())
        async with asyncio.timeout(60):
            while not log:
                await asyncio.sleep(0.05)
        assert h.pages() == []
    await running
    assert len(h.pages()) == 2


async def test_when_every_file_is_refused_the_case_does_not_stay_in_the_security_check(h: Harness, flag: None) -> None:
    await h.upload(text_pdf(lines(1)) + eicar())
    await cut_only(h)
    assert processing_state(h) == "attention_needed"


class Versioned:
    """Storage of a bucket that keeps versions: says which it gave and remembers which was asked for."""

    def __init__(self, inner: CaseFileStorage) -> None:
        self.inner = inner
        self.asked: list[str | None] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def get_pinned(self, path: str, *, version: str | None = None) -> tuple[bytes, str | None]:
        self.asked.append(version)
        data, _ = await self.inner.get_pinned(path)
        return data, "v1"


async def test_the_second_read_asks_for_the_version_the_scanner_was_sent(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    await h.upload(text_pdf(lines(2)))
    versions = Versioned(h.storage)
    wiring.current().storage = versions
    await cut_only(h)
    assert len(h.pages()) == 2
    assert versions.asked[0] is None and len(versions.asked) > 1 and set(versions.asked[1:]) == {"v1"}


async def test_only_so_many_windows_are_in_memory_at_once(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "WINDOW", 1)
    real = ingest._Pass.window
    inside = most = 0

    async def window(*args: Any) -> None:
        nonlocal inside, most
        inside += 1
        most = max(most, inside)
        try:
            await real(*args)
        finally:
            inside -= 1

    monkeypatch.setattr(ingest._Pass, "window", window)
    await h.upload(text_pdf(lines(6)))
    await cut_only(h)
    assert len(h.pages()) == 6 and 0 < most <= ingest.WINDOWS_IN_FLIGHT


@pytest.mark.parametrize("flag_then", ["1", "0"], ids=["flag-on", "flag-off"])
async def test_a_blocked_files_hidden_page_is_never_drawn_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch, flag_then: str
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    one_window_at_a_time(monkeypatch)
    infected: list[int] = []
    die_at(h, 7, then=lambda: infected.append(1))
    alter_reads(monkeypatch, lambda n, c: c + eicar() if infected else c)
    await h.upload(text_pdf(lines(4)))
    await cut_only(h)
    lose_image(h, 1)
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", flag_then)
    log: list[str] = []
    spy_parser(monkeypatch, log)
    await run_again(h)
    assert log == [] and h.pages()[0]["image_path"] is None


async def test_a_refused_archive_is_not_announced_as_ready(h: Harness, flag: None) -> None:
    await h.upload(zipped({"a.pdf": text_pdf(lines(1))}, encrypted=True), filename="records.zip")
    await cut_only(h)
    sent = h.admin.execute(
        "select count(*) from app.notifications where case_id = %s and kind = %s", (h.case_id, service.READY)
    ).fetchone()
    assert sent is not None and sent[0] == 0
