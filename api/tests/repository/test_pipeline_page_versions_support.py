"""A case with pages, words and a worker-job connection, for the page version and obligation tests. Made-up words."""

from __future__ import annotations

import contextlib
import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import psycopg

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.words_fingerprint import WordForFingerprint
from app.features.pipeline import page_versions, paths, repo
from tests.support.seed import Seed

BOX = (0.1, 0.1, 0.2, 0.1, 0.2, 0.2, 0.1, 0.2)


def words(*texts: str) -> list[WordForFingerprint]:
    return [WordForFingerprint(f"p1w{n}", n, BOX, t.encode(), False, False) for n, t in enumerate(texts, start=1)]


def sha(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


@dataclass
class World:
    admin: psycopg.Connection
    seed: Seed
    worker_dsn: str
    expert: uuid.UUID
    case_id: uuid.UUID
    crypto: CaseCrypto
    document: uuid.UUID
    pages: list[uuid.UUID]

    def halves(self, parent: uuid.UUID, *numbers: int) -> list[uuid.UUID]:
        """The pages of one generated document holding the halves of `parent`."""
        document = self.seed.document(self.case_id)
        self.admin.execute("update app.documents set split_of_page_id = %s where id = %s", (parent, document))
        return [self.seed.page(self.case_id, document, number) for number in numbers]

    async def replacement(self, page: uuid.UUID, number: int) -> uuid.UUID:
        """A clearer copy replaces `page`: its document cut into one page, linked as the replace route links it."""
        document = self.seed.document(self.case_id)
        new = self.seed.page(self.case_id, document, number)
        self.admin.execute(
            "insert into app.page_replacements (case_id, bundle_id, page_id, document_id, requested_by)"
            " select %s, bundle_id, %s, %s, %s from app.cases where id = %s",
            (self.case_id, page, document, self.expert, self.case_id),
        )
        async with self.job() as conn:
            assert (await repo.link_replacements(conn, self.case_id))[page][0] == new
        return new

    def entry(self, page: uuid.UUID, first: int = 1, last: int = 2, kind: str = "zz_kind") -> uuid.UUID:
        entry = uuid.uuid4()
        self.admin.execute(
            "insert into app.record_entries (id, bundle_id, page_id, kind, first_n, last_n, extraction_version)"
            " select %s, bundle_id, id, %s, %s, %s, 'zz' from app.pages where id = %s",
            (entry, kind, first, last, page),
        )
        return entry

    @contextlib.asynccontextmanager
    async def job(self) -> AsyncIterator[psycopg.AsyncConnection]:
        """One transaction as a job on this case sees it."""
        async with await psycopg.AsyncConnection.connect(self.worker_dsn) as conn, conn.transaction():
            await conn.execute("select set_config('app.job_case_id', %s, true)", (str(self.case_id),))
            yield conn

    async def version(self, page: uuid.UUID, event: str = "ingest:1", picture: str = "a") -> uuid.UUID:
        async with self.job() as conn:
            made = await page_versions.new_source_version(conn, self.case_id, page, event, sha(picture))
        assert made is not None
        return made

    async def text(self, page: uuid.UUID, *texts: str, event: str = "ocr:1") -> uuid.UUID:
        async with self.job() as conn:
            made = await page_versions.new_text_version(conn, self.case_id, page, event, words(*texts), self.crypto)
        assert made is not None
        return made

    async def stored_words(self, page: uuid.UUID, *texts: str) -> None:
        async with self.job() as conn:
            for word in words(*texts):
                sealed = await self.crypto.encrypt(
                    conn, self.case_id, word.text, purpose=paths.word_purpose(page, word.word_id)
                )
                await conn.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence,"
                    " handwritten, struck, source) select id, bundle_id, %s, %s, %s, %s, 0.9, false, false, 'ocr'"
                    " from app.pages where id = %s",
                    (word.n, word.word_id, sealed, list(BOX), page),
                )
            await conn.execute("update app.pages set text_source = 'ocr' where id = %s", (page,))

    def listed(self, *pages: uuid.UUID) -> None:
        """The entries of these pages were looked for, as a run does once it has their words."""
        self.admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, extracted_at, entries_extracted_at)"
            " select id, bundle_id, now(), now() from app.pages where id = any(%s)"
            " on conflict (page_id) do update set extracted_at = now(), entries_extracted_at = now()",
            (list(pages),),
        )

    def rows(self, query: str, *params: object) -> list[tuple[object, ...]]:
        return self.admin.execute(query, params or (self.case_id,)).fetchall()


def make_world(admin: psycopg.Connection, seed: Seed, worker_dsn: str, pages: int = 2) -> World:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    document = seed.document(case_id)
    made = [seed.page(case_id, document, n) for n in range(1, pages + 1)]
    return World(admin, seed, worker_dsn, expert, case_id, CaseCrypto(LocalKeyProvider.generate()), document, made)
