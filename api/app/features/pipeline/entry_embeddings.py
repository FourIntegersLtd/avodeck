"""The stored vector of each record entry (`entry_embeddings`, migration 0155, decision 0048).

`fill` makes the vectors a case's entries do not have yet, from their words with identifiers stripped (rule 7), with
the cell's own local embedder. The `score_focus` job calls it for a version that froze the meaning search per entry, so
a case without that search costs nothing. The embedder is asked with no transaction open.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from psycopg import AsyncConnection

from app.core.ai import embed, pii
from app.core.jobs import JobContext
from app.features.pipeline import extract
from app.features.pipeline.focus_repo import EntryRow
from app.features.pipeline.focus_text import open_words, words_of
from app.features.pipeline.wiring import PipelineServices

log = logging.getLogger(__name__)
Vector = tuple[float, ...]


async def stored(conn: AsyncConnection, case_id: uuid.UUID, model: str) -> dict[uuid.UUID, Vector]:
    """The vectors of the case's bundle made by `model`; another model's are not comparable."""
    cur = await conn.execute(
        "select entry_id, embedding::text from app.entry_embeddings"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and model = %s",
        (case_id, model),
    )
    return {entry: tuple(float(v) for v in text.strip("[]").split(",") if v) for entry, text in await cur.fetchall()}


async def store(conn: AsyncConnection, model: str, made: Sequence[tuple[EntryRow, Vector]]) -> None:
    """One vector for each entry. An entry that has gone, or whose words changed since they were read, is skipped: the
    entry is locked while its place is compared, so a card split at the same moment cannot keep the old vector."""
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.entry_embeddings (entry_id, bundle_id, model, embedding)"
            " select id, bundle_id, %s, %s::extensions.vector from app.record_entries"
            " where id = %s and page_id = %s and first_n = %s and last_n = %s for share"
            " on conflict (entry_id) do update set model = excluded.model, embedding = excluded.embedding,"
            " updated_at = now()",
            [
                (model, "[" + ",".join(map(str, vector)) + "]", r.entry_id, r.page_id, r.first_n, r.last_n)
                for r, vector in made
            ],
        )


async def fill(
    ctx: JobContext,
    services: PipelineServices,
    pack: Any,
    who: Any,
    entries: Sequence[EntryRow],
    have: Mapping[uuid.UUID, Vector],
) -> dict[uuid.UUID, Vector]:
    """A vector for each of `entries`, in their order: the ones in `have` and those made now. An entry with no words
    has none. When the embedder does not answer, the entries still waiting have none either; only the kind of error is
    logged."""
    vectors = dict(have)
    waiting = [row for row in entries if row.entry_id not in have]
    model = services.embedder.model
    for start in range(0, len(waiting), embed.BATCH):
        ready: list[tuple[EntryRow, str]] = []
        async with ctx.transaction() as conn:
            page, words = None, []
            for row in waiting[start : start + embed.BATCH]:
                if row.page_id != page:
                    page, words = row.page_id, await open_words(conn, ctx.case_id, services, row.page_id)
                if inside := words_of(row, words):
                    ready.append((row, extract.plain_text([(w.word_id, w.text) for w in inside])))
        try:
            stripped = [
                pii.strip(text, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth) for _, text in ready
            ]
            made = await embed.embed_batches(services.embedder, stripped)
        except Exception as exc:
            log.warning("entries could not be embedded for case %s: %s", ctx.case_id, type(exc).__name__)
            break
        rows = [(row, vector) for (row, _), vector in zip(ready, made, strict=True)]
        if rows:
            async with ctx.transaction() as conn:
                await store(conn, model, rows)
        vectors |= {row.entry_id: vector for row, vector in rows}
    return {row.entry_id: vectors[row.entry_id] for row in entries if row.entry_id in vectors}
