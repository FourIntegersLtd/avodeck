"""P2a, third round of review findings on the one pass (`PIPELINE_PROGRESSIVE_READY`)."""

# ruff: noqa: F811 - the fixtures are imported from the first round's tests

from __future__ import annotations

import asyncio
import gc
import io
import uuid
import weakref
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from app.core import sandbox
from app.core.scan import RecordedScanner
from app.features.pipeline import convert, ingest, repo, shared, wiring
from tests.repository.test_pipeline_streaming_ingest import (  # noqa: F401 - fixtures
    cut_only,
    files_of,
    flag,
    h,
    lines,
    one_window_at_a_time,
    only_split,
    storage,
    stored_files,
)
from tests.repository.test_pipeline_streaming_second import stored_zip
from tests.repository.test_pipeline_support import Harness, text_pdf

pytestmark = pytest.mark.anyio


def keep_ctx(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The job's context, as the pass was given it."""
    seen: list[Any] = []
    real = ingest._draw

    async def draw(ctx: Any, *args: Any, **kwargs: Any) -> None:
        seen.append(ctx)
        await real(ctx, *args, **kwargs)

    monkeypatch.setattr(ingest, "_draw", draw)
    return seen


def document_of(h: Harness) -> uuid.UUID:
    row = h.admin.execute(
        "select id from app.documents where bundle_id = (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


# --- 1: a bad verdict and a window being stored -------------------------------------------------------


async def test_no_window_is_stored_after_another_worker_found_the_file_infected(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_window_at_a_time(monkeypatch)
    contexts = keep_ctx(monkeypatch)
    real = shared.seal_all
    sealed: list[int] = []

    async def seal(*args: Any, **kwargs: Any) -> Any:
        sealed.append(1)
        if len(sealed) == 2:  # window 1 is stored, window 2 is drawn
            await ingest._refuse(contexts[0], document_of(h), "Synthetic-Signature")
        return await real(*args, **kwargs)

    monkeypatch.setattr(ingest, "seal_all", seal)
    await h.upload(text_pdf(lines(6)))
    await cut_only(h)
    pages = h.pages()
    assert [p["bundle_page_no"] for p in pages] == [1, 2]
    assert all(p["quarantined"] for p in pages)
    assert await stored_files(h) == files_of(h, pages)
    assert len(sealed) == 2  # the third window is not even drawn


async def test_a_verdict_arriving_while_a_window_is_stored_hides_its_pages(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    contexts = keep_ctx(monkeypatch)
    real = repo.record_new_pages
    verdicts: list[asyncio.Task[None]] = []

    async def record(conn: Any, page_ids: list[uuid.UUID]) -> None:
        verdicts.append(asyncio.create_task(ingest._refuse(contexts[0], document_of(h), "Synthetic-Signature")))
        await asyncio.sleep(0.5)  # the rows are inserted and not yet committed
        await real(conn, page_ids)

    monkeypatch.setattr(repo, "record_new_pages", record)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    await asyncio.gather(*verdicts)
    pages = h.pages()
    assert len(pages) == 3 and all(p["quarantined"] for p in pages)


# --- 2: memory charged while it is held --------------------------------------------------------------


async def test_a_member_is_let_go_before_the_next_is_loaded(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    members = {f"{n}.pdf": text_pdf(lines(2, n)) for n in ("a", "b")}
    data = stored_zip(members)
    monkeypatch.setattr(ingest, "_budget", ingest.Budget(len(data) + max(map(len, members.values()))))
    parts: list[weakref.ref[Any]] = []
    held_when_loading: list[int] = []

    def part(*args: Any, **kwargs: Any) -> Any:
        made = real_part(*args, **kwargs)
        parts.append(weakref.ref(made))
        return made

    real_part, real_run = ingest._Part, sandbox.run

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if fn.__name__ == "zip_member":
            gc.collect()
            held_when_loading.append(sum(1 for r in parts if (p := r()) is not None and p.data is not None))
        return await real_run(fn, *args, **kwargs)

    monkeypatch.setattr(ingest, "_Part", part)
    monkeypatch.setattr(sandbox, "run", run)
    await h.upload(data, filename="records.zip")
    await cut_only(h)
    assert len(h.pages()) == 4
    assert held_when_loading == [0, 0]


async def test_a_converted_files_result_is_charged_before_it_is_held(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(out, "PNG")
    picture = out.getvalue()
    charged: list[tuple[int, int]] = []
    real = sandbox.run

    async def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        result = await real(fn, *args, **kwargs)
        if fn.__name__ == "unpack_at":
            charged.append((ingest.budget().used, len(picture) + len(result.pdf or b"")))
        return result

    monkeypatch.setattr(sandbox, "run", run)
    await h.upload(picture, filename="scan.png")
    await cut_only(h)
    assert len(h.pages()) == 1 and charged
    assert all(used >= held for used, held in charged)
    assert ingest.budget().used == 0


# --- 3: un-hiding and a bad verdict ------------------------------------------------------------------


async def set_aside_first_page(h: Harness, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str]:
    contexts = keep_ctx(monkeypatch)
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    url = f"/v1/cases/{h.case_id}/pages/{h.pages()[0]['id']}/quarantine"
    assert (await h.client.post(url, json={"reason": "other_name"})).status_code == 200
    return contexts[0], url


async def test_a_verdict_arriving_while_a_page_is_put_back_hides_it_again(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, url = await set_aside_first_page(h, monkeypatch)
    real = repo.close_quarantine
    verdicts: list[asyncio.Task[None]] = []

    async def close(*args: Any) -> str:
        status = await real(*args)
        verdicts.append(asyncio.create_task(ingest._refuse(ctx, document_of(h), "Synthetic-Signature")))
        await asyncio.wait(verdicts, timeout=0.5)
        return status

    monkeypatch.setattr(repo, "close_quarantine", close)
    assert (await h.client.delete(url)).status_code == 200
    await asyncio.gather(*verdicts)
    assert all(p["quarantined"] for p in h.pages())


async def test_a_page_cannot_be_put_back_while_a_bad_verdict_is_being_written(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, url = await set_aside_first_page(h, monkeypatch)
    real = repo.hide_pages
    requests: list[asyncio.Task[Any]] = []

    async def hide(conn: Any, document_id: uuid.UUID) -> None:
        await real(conn, document_id)
        requests.append(asyncio.create_task(h.client.delete(url)))
        await asyncio.wait(requests, timeout=0.5)

    monkeypatch.setattr(repo, "hide_pages", hide)
    await ingest._refuse(ctx, document_of(h), "Synthetic-Signature")
    (answer,) = await asyncio.gather(*requests)
    assert answer.status_code == 200
    assert all(p["quarantined"] for p in h.pages())


# --- 4: a charge is given back when no memory file can be made ----------------------------------------


def no_memory_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails() -> None:
        raise OSError("synthetic")

    monkeypatch.setattr(ingest, "_budget", ingest.Budget(1000))
    monkeypatch.setattr(sandbox, "MemoryFile", fails)


async def test_reading_again_gives_the_charge_back(monkeypatch: pytest.MonkeyPatch) -> None:
    no_memory_file(monkeypatch)
    files = ingest._Files(None, None)  # type: ignore[arg-type]
    with pytest.raises(OSError):
        await files._read(None, 10)  # type: ignore[arg-type]
    assert ingest.budget().used == 0


async def test_converting_gives_the_charge_back(monkeypatch: pytest.MonkeyPatch) -> None:
    no_memory_file(monkeypatch)
    held = ingest._Held(SimpleNamespace(path="unused"), size=10)  # type: ignore[arg-type]
    with pytest.raises(OSError):
        async with ingest._converted(held, "a.docx", None):  # type: ignore[arg-type]
            pass
    assert ingest.budget().used == 0


# --- 5: a passing system error is not a bad archive ---------------------------------------------------


@pytest.mark.parametrize("error", [OSError, MemoryError])
async def test_a_system_error_while_sniffing_is_raised(
    monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def fails(*args: Any) -> None:
        raise error("synthetic")

    monkeypatch.setattr(convert, "sniff_path", fails)
    monkeypatch.setattr(convert, "sniff", fails)
    with pytest.raises(error):
        await ingest._sniffed("unused", "records.zip")
    services = SimpleNamespace(scanner=RecordedScanner())
    with pytest.raises(error):
        await ingest._member(None, services, ingest._Part("a.zip", 1, data=b"x"), None)  # type: ignore[arg-type]


# --- 6: the revision lock comes first ----------------------------------------------------------------


async def test_a_window_takes_the_revision_lock_before_it_writes_a_page(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = repo.insert_page
    locks: list[int] = []

    async def insert(conn: Any, *args: Any, **kwargs: Any) -> bool:
        cur = await conn.execute(
            "select count(*) from pg_locks where locktype = 'advisory' and pid = pg_backend_pid() and granted"
        )
        row = await cur.fetchone()
        locks.append(row[0])
        return await real(conn, *args, **kwargs)

    monkeypatch.setattr(repo, "insert_page", insert)
    wiring.current().scanner = RecordedScanner()
    await h.upload(text_pdf(lines(2)))
    await cut_only(h)
    assert locks and all(locks)


# --- 7: a bad verdict while another worker numbers or finishes the same file -------------------------


@pytest.mark.parametrize("step", ["set_media_type", "mark_split"])
async def test_a_verdict_waits_its_turn_while_the_file_is_numbered_or_finished(
    h: Harness, flag: None, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    contexts = keep_ctx(monkeypatch)
    real_run = ingest._number_one
    real = getattr(repo, step)
    verdicts: list[asyncio.Task[None]] = []

    async def number(ctx: Any, *args: Any) -> None:
        contexts.append(ctx)
        await real_run(ctx, *args)

    async def held(conn: Any, document_id: uuid.UUID, *args: Any) -> None:
        await real(conn, document_id, *args)  # the scan's row is now held
        if not verdicts:
            verdicts.append(asyncio.create_task(ingest._refuse(contexts[0], document_id, "Synthetic-Signature")))
            await asyncio.wait(verdicts, timeout=0.5)

    monkeypatch.setattr(ingest, "_number_one", number)
    monkeypatch.setattr(repo, step, held)
    await h.upload(text_pdf(lines(3)))
    await cut_only(h)
    await asyncio.gather(*verdicts)  # neither is the victim of a deadlock
    row = h.admin.execute("select clean from app.document_scans where document_id = %s", (document_of(h),)).fetchone()
    assert verdicts and row is not None and row[0] is False
    assert all(p["quarantined"] for p in h.pages())
