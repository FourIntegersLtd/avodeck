"""The words of an entry, opened in the worker for focused review's searches. Never logged and never stored."""

from __future__ import annotations

import uuid

from psycopg import AsyncConnection

from app.features.pipeline import focus, focus_repo, paths
from app.features.pipeline.wiring import PipelineServices

PageWords = list[tuple[int, focus.Word]]  # each word with its place on the page


async def open_words(
    conn: AsyncConnection, case_id: uuid.UUID, services: PipelineServices, page_id: uuid.UUID
) -> PageWords:
    return [
        (
            w.n,
            focus.Word(
                w.word_id,
                (
                    await services.crypto.decrypt(
                        conn, case_id, w.sealed, purpose=paths.word_purpose(page_id, w.word_id)
                    )
                ).decode(),
            ),
        )
        for w in await focus_repo.sealed_words(conn, page_id)
    ]


def words_of(row: focus_repo.EntryRow, words: PageWords) -> tuple[focus.Word, ...]:
    return tuple(w for n, w in words if row.first_n <= n <= row.last_n)
