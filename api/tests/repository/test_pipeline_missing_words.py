"""T-07c reads a page's words only when the page names another document.

A page with no `references_out` (or no stored answer) needs nothing from its words: it is only marked as checked, in
the transaction that opened its answer. A page that names a document is asked about exactly as before. Round trips and
bytes are counted by a proxy between the pool and Postgres (`test_foundation_db_round_trips.py`). Synthetic text only;
messages hold counts, never page words (rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the audit's first file)

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.core.ai.answers import page_subject, reference_subject
from app.core.db import Database
from app.core.jobs import JobContext
from app.features.pipeline import missing, paths, repo, service, wiring
from tests.repository.test_foundation_db_round_trips import LATENCY, Turns, _pipe
from tests.repository.test_pipeline_support import Harness, text_pdf
from tests.security.test_pipeline_ai_injection import (  # noqa: F401  (fixtures)
    PACK,
    Fake,
    Start,
    process,
    start,
    storage,
)

pytestmark = pytest.mark.anyio

LETTER = [
    "Practice letter about the review appointment on 03/04/2024",
    "Colonoscopy report dated 05/04/2024 to follow from the hospital",
    "Ultrasound scan result is awaited",
]
LONG = [" ".join(f"entry{line}x{n}" for n in range(8)) for line in range(50)]  # 400 words
SHORT = ["Seen today with cough and no fever"]


class Wire(Turns):
    """Round trips, and the bytes the server sent."""

    received = 0

    def server(self, data: bytes) -> None:
        super().server(data)
        self.received += len(data)


@pytest.fixture
async def wire(worker_dsn: str) -> AsyncIterator[tuple[Database, Wire]]:
    """The worker's pool (one connection) behind the counting proxy."""
    params = conninfo_to_dict(worker_dsn)
    host, port = str(params.get("host") or "127.0.0.1"), int(params.get("port") or 5432)
    seen = Wire()
    tasks: set[asyncio.Task[None]] = set()

    async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
        server_r, server_w = await asyncio.open_connection(host, port)
        for pipe in (_pipe(client_r, server_w, seen.client), _pipe(server_r, client_w, seen.server, LATENCY)):
            tasks.add(asyncio.ensure_future(pipe))

    proxy = await asyncio.start_server(handle, "127.0.0.1", 0)
    database = Database(
        make_conninfo(worker_dsn, host="127.0.0.1", port=str(proxy.sockets[0].getsockname()[1])), max_size=1
    )
    await database.open()
    try:
        yield database, seen
    finally:
        await database.close()
        for task in tasks:
            task.cancel()
        proxy.close()


async def answered(h: Harness, page_id: uuid.UUID, references: list[dict[str, Any]] | None) -> None:
    """Give the page a sealed answer naming these documents (None: no stored answer) and make it wait for T-07c."""
    sealed = None
    if references is not None:
        async with h.worker_db.job(h.case_id) as conn:
            sealed = await h.crypto.encrypt(
                conn,
                h.case_id,
                json.dumps({"references_out": references}).encode(),
                purpose=paths.extraction_purpose(page_id),
            )
    h.admin.execute(
        "update app.page_analysis set extraction = %s, references_checked_at = null where page_id = %s",
        (sealed, page_id),
    )


def unchecked(h: Harness) -> int:
    row = h.admin.execute(
        "select count(*) from app.page_analysis where page_id = any(%s) and references_checked_at is null",
        ([p["id"] for p in h.pages()],),
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def words_read(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """The pages whose words were read."""
    read: list[uuid.UUID] = []
    real: Callable[..., Awaitable[list[repo.StoredWord]]] = repo.words_of

    async def words_of(conn: Any, page_id: uuid.UUID) -> list[repo.StoredWord]:
        read.append(page_id)
        return await real(conn, page_id)

    monkeypatch.setattr(repo, "words_of", words_of)
    return read


async def test_a_page_that_names_no_document_is_checked_without_its_words(
    start: Start, wire: tuple[Database, Wire], words_read: list[uuid.UUID]
) -> None:
    fake = Fake()
    h = await start(fake)
    await process(h, text_pdf([LONG, SHORT]))
    long_page, other = (p["id"] for p in h.pages())
    words_read.clear()
    fake.requests.clear()
    database, seen = wire
    ctx = JobContext(database, uuid.uuid4(), h.case_id, "process_pages", 1)

    async def cost(*pages: tuple[uuid.UUID, list[dict[str, Any]] | None]) -> tuple[int, int]:
        for page_id, references in pages:
            await answered(h, page_id, references)
        trips, received = seen.count, seen.received
        await service._missing(ctx, wiring.current())
        assert unchecked(h) == 0, "a page left unchecked is asked for on every run"
        return seen.count - trips, seen.received - received

    await cost((other, []), (long_page, []))  # the first run also fetches the case key and prepares statements
    one = await cost((other, []))
    both = await cost((other, []), (long_page, []))
    no_answer = await cost((other, []), (long_page, None))

    # A page: the "has the case been stopped?" question (3 trips), then BEGIN with its settings, the page's answer, the
    # mark and COMMIT (it was 10 trips and 71 KB for a page of 400 words).
    assert (both[0] - one[0], no_answer[0] - one[0]) == (7, 7)
    assert both[1] - one[1] < 2_000, "the page's words did not cross the network"
    assert words_read == [], f"words read for {len(words_read)} pages that name no document"
    assert fake.requests == []
    assert h.admin.execute("select count(*) from app.missing_items where case_id = %s", (h.case_id,)).fetchone() == (0,)


async def test_a_page_that_names_documents_is_asked_about_as_before(
    start: Start, admin: psycopg.Connection, words_read: list[uuid.UUID]
) -> None:
    """The numbering counts a reference that is skipped, the subject is the page's and the reference's words, and a
    date on a struck word is not used."""
    fake = Fake()
    h = await start(fake)
    await process(h, text_pdf([LETTER, SHORT, LONG]))
    pages = [p["id"] for p in h.pages()]
    async with h.worker_db.job(h.case_id) as conn:
        stored = await repo.words_of(conn, pages[0])
        ordered = [
            (
                w.word_id,
                (
                    await h.crypto.decrypt(conn, h.case_id, w.sealed, purpose=paths.word_purpose(pages[0], w.word_id))
                ).decode(),
            )
            for w in stored
        ]
    ids = {text: word_id for word_id, text in ordered}
    scan, colonoscopy = [ids["Ultrasound"], ids["scan"]], [ids["Colonoscopy"], ids["report"]]
    admin.execute(
        "update app.ocr_words set struck = true where page_id = %s and word_id = %s", (pages[0], ids["03/04/2024"])
    )
    await answered(
        h,
        pages[0],
        [
            {"described_document": "Not on the page", "date": None, "word_ids": ["p1w999"]},
            {"described_document": "Colonoscopy report", "date": "05/04/2024", "word_ids": colonoscopy},
            {"described_document": "Ultrasound scan", "date": "03/04/2024", "word_ids": scan},
        ],
    )
    await answered(h, pages[1], [])
    words_read.clear()
    fake.requests.clear()

    await h.enqueue("process_pages")
    assert set((await h.drain()).values()) == {"done"}

    assert words_read == [pages[0]], "only the page that names documents has its words read"
    assert unchecked(h) == 0
    async with h.worker_db.job(h.case_id) as conn:
        listed = missing.candidates(await repo.gap_pages(conn, h.case_id), None, 1)
    subject = page_subject(ordered)
    asked = {
        "p1-r2": (["Colonoscopy", "report"], "2024-04-05", colonoscopy),
        "p1-r3": (["Ultrasound", "scan"], None, scan),  # its date is struck out on the page
    }
    task = missing.task_for(PACK)
    sent = {r.text.split("\n", 1)[0].removeprefix("reference_id: "): r for r in fake.of("T-07c")}
    assert sorted(sent) == sorted(asked) and len(fake.requests) == 2
    for reference_id, (cited, date, word_ids) in asked.items():
        request = sent[reference_id]
        when = dt.date.fromisoformat(date) if date else None
        same = request.text == missing.request_text(reference_id, cited, when, listed)
        assert same, f"{reference_id}: the request text changed"
        assert request.subject == reference_subject(subject, word_ids)
        assert request.system == task.system and request.schema == task.schema
    rows = admin.execute(
        "select reference_key, word_ids, reference_date::text, status from app.missing_items where case_id = %s"
        " order by reference_key",
        (h.case_id,),
    ).fetchall()
    assert rows == [("r2", colonoscopy, "2024-04-05", "open"), ("r3", scan, None, "open")]
