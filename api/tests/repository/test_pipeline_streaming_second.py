"""P2a, second round of review findings on the one pass (`PIPELINE_PROGRESSIVE_READY`)."""

# ruff: noqa: F811 - the fixtures are imported from the first round's tests

from __future__ import annotations

import asyncio
import io
import zipfile
from typing import Any

import pytest

from app.core import sandbox
from app.core.scan import RecordedScanner, ScanResult
from app.features.pipeline import convert, ingest, repo, service, wiring
from tests.repository.test_pipeline_streaming_ingest import (  # noqa: F401 - fixtures
    Scanner,
    alter_reads,
    audited,
    cut_only,
    die_at,
    eicar,
    emailed,
    flag,
    h,
    job_codes,
    lines,
    lose_image,
    one_window_at_a_time,
    only_split,
    processing_state,
    run_again,
    scans,
    storage,
    text_pdf,
    zipped,
)
from tests.repository.test_pipeline_support import Harness

pytestmark = pytest.mark.anyio


def odd_zip() -> bytes:
    """A zip that says it needs a version no reader has: opening it raises `NotImplementedError`."""
    raw = bytearray(zipped({"a.txt": b"synthetic"}))
    for mark, at in ((b"PK\x03\x04", 4), (b"PK\x01\x02", 6)):
        raw[raw.find(mark) + at] = 99
    return bytes(raw)


# --- 1: nothing parses before the verdict -----------------------------------------------------------


async def test_no_zip_is_opened_before_the_verdict_and_a_zip_that_breaks_the_reader_is_refused(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    wiring.current().scanner = Scanner(log)
    real = convert._zip_kind

    def opened(source: Any) -> str:
        log.append("zip")
        return real(source)

    monkeypatch.setattr(convert, "_zip_kind", opened)
    await h.upload(odd_zip(), filename="records.zip")
    await cut_only(h)
    assert log[0] == "verdict:True"
    assert [(s["clean"], s["signature"]) for s in scans(h)] == [(False, "Unreadable-Archive")]
    assert job_codes(h) == [] and h.pages() == []


async def test_a_broken_zip_inside_a_zip_is_refused_and_the_rest_is_paged(h: Harness, flag: None) -> None:
    await h.upload(zipped({"bad.zip": odd_zip(), "good.pdf": text_pdf(lines(2))}), filename="records.zip")
    await cut_only(h)
    found = {s["filename"]: s["clean"] for s in scans(h)}
    assert found["bad.zip"] is False and found["good.pdf"] is True
    assert len(h.pages()) == 2


# --- 2: memory really held ---------------------------------------------------------------------------


class Held:
    """The bytes of whole files really in memory: memory files, and what is handed to or from a parser child."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.files: dict[int, int] = {}
        self.passing = self.most = 0
        write, close, run = sandbox.MemoryFile.write, sandbox.MemoryFile.close, sandbox.run
        held = self

        def writes(file: Any, data: bytes) -> None:
            write(file, data)
            held.files[id(file)] = held.files.get(id(file), 0) + len(data)
            held.seen()

        def closes(file: Any) -> None:
            held.files.pop(id(file), None)
            close(file)

        async def runs(fn: Any, *args: Any, **kwargs: Any) -> Any:
            if fn.__name__ in ("pictures", "cut_pages"):  # pages, bounded by the windows
                return await run(fn, *args, **kwargs)
            sent = sum(len(a) for a in args if isinstance(a, bytes))
            held.passing += sent
            held.seen()
            try:
                result = await run(fn, *args, **kwargs)
                held.seen(size_of(result))
                return result
            finally:
                held.passing -= sent

        monkeypatch.setattr(sandbox.MemoryFile, "write", writes)
        monkeypatch.setattr(sandbox.MemoryFile, "close", closes)
        monkeypatch.setattr(sandbox, "run", runs)

    def seen(self, more: int = 0) -> None:
        self.most = max(self.most, sum(self.files.values()) + self.passing + more)


def size_of(result: Any) -> int:
    if isinstance(result, bytes):
        return len(result)
    if isinstance(result, convert.Unpacked):
        return len(result.pdf or b"") + sum(len(m.data) for m in result.members)
    return 0


def stored_zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


async def test_an_archive_and_its_members_never_hold_more_than_the_limit(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    members = {f"{n}.pdf": text_pdf(lines(2, n)) for n in ("a", "b", "c")}
    data = stored_zip(members)
    limit = len(data) + min(map(len, members.values())) // 2
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(limit))
    held = Held(monkeypatch)
    await h.upload(data, filename="records.zip")
    await cut_only(h)
    assert len(h.pages()) == 6
    assert 0 < held.most <= limit and ingest.budget().used == 0


async def test_a_pdf_over_the_limit_is_never_held_whole_in_memory(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = text_pdf(lines(3))
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(len(data) - 1))
    held = Held(monkeypatch)
    await h.upload(data)
    await cut_only(h)
    assert len(h.pages()) == 3
    assert held.most < len(data)


# --- 3: a blocked file's pages stay hidden -----------------------------------------------------------


def block(h: Harness) -> None:
    """What a later scan that finds something does (`repo.refuse_scan` and `repo.hide_pages`)."""
    h.admin.execute(
        "update app.document_scans set clean = false, signature = 'Synthetic-Test' where bundle_id ="
        " (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )
    h.admin.execute(
        "update app.pages set quarantined = true, quarantined_at = coalesce(quarantined_at, now())"
        " where bundle_id = (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )


@pytest.mark.parametrize("first", ["quarantine", "verdict"])
async def test_ending_a_quarantine_never_shows_a_blocked_files_page(h: Harness, flag: None, first: str) -> None:
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    path = f"/v1/cases/{h.case_id}/pages/{h.pages()[0]['id']}/quarantine"
    if first == "verdict":
        block(h)
    assert (await h.client.post(path, json={"reason": "not_this_person"})).status_code == 200
    if first == "quarantine":
        block(h)
    assert (await h.client.delete(path)).status_code == 200
    assert h.pages()[0]["quarantined"]
    assert (await h.client.get(f"/v1/cases/{h.case_id}/pages/1/image")).status_code == 404


# --- 4: every page fails to draw ---------------------------------------------------------------------


async def test_when_no_page_of_a_file_can_be_drawn_the_expert_is_told(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def draw(page_pdf: bytes, rotation: int) -> Any:
        raise sandbox.SandboxError("crashed")

    with monkeypatch.context() as broken:
        broken.setattr(ingest, "draw", draw)
        await h.upload(text_pdf(lines(2)))
        await cut_only(h)
    assert [p["state"] for p in h.pages()] == ["failed", "failed"]
    assert processing_state(h) == "attention_needed"
    status = h.admin.execute("select status from app.cases where id = %s", (h.case_id,)).fetchone()
    assert status is not None and status[0] == "active"  # as today: the pages are listed as unreadable
    await h.upload(text_pdf(lines(1, "b")), filename="b.pdf")
    await cut_only(h)
    assert processing_state(h) == "pages_available"


# --- 5: nothing of the budget is held while someone waits --------------------------------------------


async def test_a_job_still_scanning_gives_its_files_up_to_one_that_waits(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget = ingest.Budget(10_000_000)
    monkeypatch.setattr(ingest, "_budget", budget)
    got: list[bool] = []
    calls: list[int] = []

    class Slow(RecordedScanner):
        async def scan(self, chunks: Any) -> ScanResult:
            result = await super().scan(chunks)
            calls.append(1)
            if len(calls) == 2:  # the first file is held while this one is still at the scanner
                try:
                    budget.give(await asyncio.wait_for(budget.take(budget.limit), 5))
                    got.append(True)
                except TimeoutError:
                    got.append(False)
            return result

    wiring.current().scanner = Slow()
    await h.upload(text_pdf(lines(1)))
    await h.upload(text_pdf(lines(1, "b")), filename="b.pdf")
    await cut_only(h)
    assert got == [True]
    assert len(h.pages()) == 2 and budget.used == 0


async def test_a_second_scan_does_not_hold_the_splits_turn(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(10_000_000))
    in_turn: list[bool] = []

    class Watching(RecordedScanner):
        async def scan(self, chunks: Any) -> ScanResult:
            in_turn.append(service._splits().locked())
            return await super().scan(chunks)

    wiring.current().scanner = Watching()
    altered: list[int] = []
    die_at(h, 1, then=lambda: altered.append(1))
    seen = alter_reads(monkeypatch, lambda n, c: c + b" " if altered and n == 2 else c)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert seen and in_turn == [False, False] and len(h.pages()) == 3


# --- 6: a file's own reserved numbers ----------------------------------------------------------------


async def test_a_file_numbered_by_another_worker_is_not_counted_against_itself(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    monkeypatch.setattr(service, "LIMITS", replace(service.LIMITS, max_bundle_pages=3))
    real = ingest._number_one

    async def twice(ctx: Any, services: Any, files: Any, doc: Any, limits: Any) -> None:
        await real(ctx, services, files, doc, limits)
        await real(ctx, services, files, doc, limits)  # the second worker, with the list read before the first

    monkeypatch.setattr(ingest, "_number_one", twice)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    assert [s["unreadable_reason"] for s in scans(h)] == [None]
    assert len(h.pages()) == 3


# --- 7: a redraw that finds the file altered ---------------------------------------------------------


async def test_a_redraw_that_finds_the_file_altered_keeps_the_stored_pages(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    lose_image(h, 1)
    alter_reads(monkeypatch, lambda n, c: c + b" ")
    await run_again(h)
    assert [s["unreadable_reason"] for s in scans(h)] == [None]
    assert h.pages()[1]["image_path"] is not None


# --- 8: the worse verdict wins -----------------------------------------------------------------------


async def test_an_infected_verdict_wins_over_a_clean_one_already_recorded(h: Harness, flag: None) -> None:
    class Beaten(RecordedScanner):
        async def scan(self, chunks: Any) -> ScanResult:
            result = await super().scan(chunks)
            h.admin.execute(  # another worker's clean verdict lands first
                "insert into app.document_scans (document_id, bundle_id, clean)"
                " select id, bundle_id, true from app.documents"
                " where bundle_id = (select bundle_id from app.cases where id = %s)",
                (h.case_id,),
            )
            return result

    wiring.current().scanner = Beaten()
    await h.upload(text_pdf(lines(1)) + eicar())
    await cut_only(h)
    (scan,) = scans(h)
    assert not scan["clean"] and scan["signature"]
    assert h.pages() == [] and audited(h, "document.infected") == 1


# --- 9 and 10 ----------------------------------------------------------------------------------------


async def test_the_files_in_an_archive_are_numbered_in_archive_order(h: Harness, flag: None) -> None:
    names = [f"{n}.pdf" for n in "fedcba"]
    await h.upload(zipped({name: text_pdf(lines(1, name[0])) for name in names}), filename="records.zip")
    await cut_only(h)
    rows = h.admin.execute(
        "select d.filename from app.pages p join app.documents d on d.id = p.document_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        (h.case_id,),
    ).fetchall()
    assert [r[0] for r in rows] == names


async def test_stop_during_numbering_pauses_the_job_and_it_finishes_when_run_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def asked(conn: Any, job_id: Any) -> bool:
        cur = await conn.execute("select exists (select 1 from app.document_scans where first_page_no is not null)")
        row = await cur.fetchone()
        return bool(row and row[0])

    with monkeypatch.context() as stopping:
        stopping.setattr(repo, "cancel_requested", asked)
        await h.upload(text_pdf(lines(2)))
        await h.upload(text_pdf(lines(2, "b")), filename="b.pdf")
        await cut_only(h)
    assert job_codes(h) == ["cancelled"] and h.pages() == []
    await run_again(h)
    assert [p["bundle_page_no"] for p in h.pages()] == [1, 2, 3, 4]


# --- what does not fit goes through scratch files ----------------------------------------------------


@pytest.mark.parametrize("filename", ["records.zip", "note.eml"])
async def test_with_no_room_at_all_the_files_inside_are_stored_in_pieces_and_paged(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch, filename: str
) -> None:
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(0))
    monkeypatch.setattr(ingest, "MEMBER_CHUNK", 500)
    member = text_pdf(lines(2, "att"))
    data = zipped({"a.pdf": member}) if filename.endswith("zip") else emailed("a.pdf", member)
    await h.upload(data, filename=filename)
    await cut_only(h)
    assert job_codes(h) == [] and ingest.budget().used == 0
    assert [s["clean"] for s in scans(h)] == [True, True]
    inside = h.admin.execute(
        "select count(*) from app.pages p join app.documents d on d.id = p.document_id where d.filename = 'a.pdf'"
        " and p.bundle_id = (select bundle_id from app.cases where id = %s) and p.image_path is not null",
        (h.case_id,),
    ).fetchone()
    assert inside is not None and inside[0] == 2
    stored = await h.storage.list_recursive(f"cases/{h.case_id}")
    assert sum("/file-0" in path for path in stored) > 1
