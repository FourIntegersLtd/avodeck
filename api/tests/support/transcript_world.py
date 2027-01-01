"""A case with pages, sealed OCR words and record entries, for the records transcript tests (ADR 0028).

Arranged as the local admin role, like `tests/support/seed.py`. Every value is synthetic. Each entry is one or
more printed lines; every word is stored sealed under the case key (the way slice A stores them), one line below
the last, so the reader's line breaks come from the boxes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

import psycopg

from app.core.crypto import CaseCrypto
from app.features.pipeline.paths import word_purpose

LINE_HEIGHT = 40.0


@dataclass(frozen=True)
class Spec:
    kind: str
    lines: tuple[str, ...]
    day: date | None = None
    role: str | None = None
    specialty: str | None = None


@dataclass
class Built:
    page_id: uuid.UUID
    entry_ids: list[uuid.UUID] = field(default_factory=list)
    word_ids: list[str] = field(default_factory=list)


async def add_document(aconn: psycopg.AsyncConnection, case: uuid.UUID) -> uuid.UUID:
    doc = uuid.uuid4()
    await aconn.execute(
        "insert into app.documents (id, bundle_id, kind, filename, sha256)"
        " values (%s, (select bundle_id from app.cases where id = %s), 'records', 'f.pdf', %s)",
        (doc, case, "0" * 64),
    )
    return doc


async def add_page(
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    case: uuid.UUID,
    document: uuid.UUID,
    number: int,
    specs: list[Spec],
    *,
    unreadable: bool = False,
    duplicate_of: uuid.UUID | None = None,
    duplicate_status: str = "confirmed",  # PV-09: a copy is set aside only once confirmed; "suggested" is still read
    superseded_by: uuid.UUID | None = None,
    quarantined: bool = False,
    analysed: bool = True,
    failed: bool = False,
) -> Built:
    page = uuid.uuid4()
    await aconn.execute(
        "insert into app.pages (id, bundle_id, document_id, bundle_page_no, unreadable, duplicate_of_page_id,"
        " superseded_by_page_id, quarantined)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s, %s)",
        (page, case, document, number, unreadable, duplicate_of, superseded_by, quarantined),
    )
    if analysed:
        await aconn.execute(
            "insert into app.page_analysis (page_id, bundle_id, extracted_at, entries_extracted_at, needs_human,"
            " entries_failed_at, duplicate_status) values (%s, (select bundle_id from app.cases where id = %s), now(),"
            " case when %s then null else now() end, %s, case when %s then now() end, %s)",
            (page, case, failed, failed, failed, duplicate_status if duplicate_of else None),
        )
    await aconn.execute(  # as the backfill left a page: a read naming no version still opens it
        "with s as (insert into app.page_source_versions (case_id, page_id, source_event, legacy)"
        " values (%s, %s, 'backfill:zz', true) returning id)"
        " insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) select %s, %s, s.id, %s, 0, 'zz:words' from s",
        (case, page, case, page, bytes(32)),
    )
    built = Built(page)
    n = 0
    row = 0
    for spec in specs:
        first = n + 1
        rows = []
        for line in spec.lines:
            x = 60.0
            for word in line.split():
                n += 1
                wid = f"p{number}w{n}"
                x1 = x + 11.0 * len(word)
                y = 80.0 + row * LINE_HEIGHT
                sealed = await crypto.encrypt(aconn, case, word.encode(), purpose=word_purpose(page, wid))
                rows.append((page, case, n, wid, sealed, [x, y, x1, y, x1, y + 24.0, x, y + 24.0]))
                built.word_ids.append(wid)
                x = x1 + 10.0
            row += 1
        async with aconn.cursor() as cur:
            await cur.executemany(
                "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s::real[], 0.99, 'ocr')",
                rows,
            )
        entry = uuid.uuid4()
        await aconn.execute(
            "insert into app.record_entries (id, page_id, bundle_id, kind, first_n, last_n, author_role, specialty,"
            " event_date, date_basis, extraction_version)"
            " values (%s, %s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s, %s, %s, 'v1')",
            (
                entry,
                page,
                case,
                spec.kind,
                first,
                n,
                spec.role,
                spec.specialty,
                spec.day,
                "printed" if spec.day else None,
            ),
        )
        built.entry_ids.append(entry)
    return built
