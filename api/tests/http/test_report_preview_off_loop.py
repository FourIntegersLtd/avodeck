"""A preview page (`GET .../report/preview/{n}`) is fetched and drawn without making anyone else wait.

The report PDF is fetched with no database connection held, and the page is drawn on a worker thread, not on
the event loop, under the one lock every use of PDFium in the API process takes (`core/pdf.py`: it is not
thread-safe). A page that is not there is still 404, and a stranger is refused before anything is fetched.
"""

from __future__ import annotations

import io
import threading
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from reportlab.pdfgen.canvas import Canvas

from app.core.db import Database
from app.core.pdf import PDFIUM_LOCK
from app.core.storage import CaseFileStorage
from app.features.report import pdf_out
from tests.fixtures.report.world import CRYPTO, Reads, World, app_for, build
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def combo() -> Combo:
    return LAUNCH


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads, storage: CaseFileStorage) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads, storage)


def two_pages() -> bytes:
    out = io.BytesIO()
    canvas = Canvas(out)
    for n in (1, 2):
        canvas.drawString(72, 720, f"Made-up page {n}")
        canvas.showPage()
    canvas.save()
    return out.getvalue()


@pytest.fixture
async def world(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str, combo: Combo, reads: Reads, storage: CaseFileStorage
) -> World:
    """A case whose newest draft report is a two-page PDF."""
    w = build(seed, admin, combo, reads)
    path = f"{w.case}/reports/{uuid.uuid4()}/report.pdf"
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        await storage.put(path, await CRYPTO.encrypt(conn, w.case, two_pages(), purpose=path))
    admin.execute(
        "insert into app.report_versions (case_id, version_no, type, status, display_name, pdf_path)"
        " values (%s, 1, 'main', 'draft', 'Draft 1', %s)",
        (w.case, path),
    )
    return w


async def test_the_page_is_drawn_off_the_event_loop_under_the_pdfium_lock(
    client_for: ClientFor, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[bool, bool]] = []
    real = pdf_out.pypdfium2.PdfDocument

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append((threading.current_thread() is threading.main_thread(), PDFIUM_LOCK.locked()))
        return real(*args, **kwargs)

    monkeypatch.setattr(pdf_out.pypdfium2, "PdfDocument", spy)
    got = await (await client_for(world.expert)).get(world.url("report/preview/2"))
    assert got.status_code == 200, got.text
    assert (got.headers["content-type"], got.headers["cache-control"]) == ("image/png", "private, no-store")
    assert got.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert seen == [(False, True)]  # (on the loop's thread, lock held)
    assert not PDFIUM_LOCK.locked()


async def test_the_report_is_fetched_with_no_connection_held(
    client_for: ClientFor, world: World, api_db: Database, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[int] = []
    real = storage.get

    async def get(path: str) -> bytes:
        stats = api_db.pool_stats()
        held.append(stats["pool_size"] - stats["pool_available"])
        return await real(path)

    monkeypatch.setattr(storage, "get", get)
    assert (await (await client_for(world.outsider)).get(world.url("report/preview/1"))).status_code == 404
    assert held == []
    assert (await (await client_for(world.expert)).get(world.url("report/preview/1"))).status_code == 200
    assert held == [0]


async def test_a_page_the_report_does_not_have_is_not_found(client_for: ClientFor, world: World) -> None:
    client = await client_for(world.expert)
    for page in (0, 3, -1):
        assert (await client.get(world.url(f"report/preview/{page}"))).status_code == 404
    assert not PDFIUM_LOCK.locked()
