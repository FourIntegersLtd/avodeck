"""The `score_focus` job: sorts each record entry into a pile for the case's confirmed focus (decision 0039).

It runs only while the `focus_filter` flag is on and the case has a confirmed focus version, and scores the newest
version. It opens each page's words in the worker, scores the page's entries with `pipeline/focus.py`, and stores
band, score and word ids per entry; the words are dropped as soon as the page is scored and are never logged. The
embedding signal (a page close to an issue is `possible`) is used only when the embedder answers and the stored page
vectors come from the same model; otherwise the words alone decide.

Queued by `enqueue_focus_scoring` (slice C calls it when the expert confirms a focus) and by `queue_scoring` when a
bundle finishes, or entries are split, and the case already has a confirmed focus. One job waits per case: queueing
again while one is still waiting returns it. Rerunning is safe: rows are updated in place.

The scores are written in one transaction at the end, and only if the version scored is still the newest. A run that
fails part way therefore leaves no half-finished piles, and the embedder is asked with no transaction open.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from psycopg import AsyncConnection

from app.core import flags
from app.core.ai import embed, pii
from app.core.contracts.focus import accepted_terms, current_focus_version
from app.core.jobs import JobContext
from app.features.pipeline import focus, focus_repo, paths, repo
from app.features.pipeline.wiring import PipelineServices, current, registry

log = logging.getLogger(__name__)

SCORE_FOCUS = "score_focus"
FLAG = "focus_filter"
PAGES_PER_TRANSACTION = 20


async def enqueue_focus_scoring(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID
) -> uuid.UUID | None:
    """Queues scoring for a case's focus; None while the `focus_filter` flag is off. The job scores the newest
    confirmed version, so a version confirmed after this call is scored too. Used by the setup slice when the expert
    confirms the issues, on the caller's connection."""
    if not await flags.is_enabled(conn, FLAG):
        return None
    return await _queue_once(conn, case_id)


async def _queue_once(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    """The case's waiting scoring job, or a new one. A job that is waiting reads the newest version when it starts, so
    a second request while one waits has nothing to add; a running job may have read an older version, so it does not
    count."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{SCORE_FOCUS}:{case_id}",))
    cur = await conn.execute(
        "select id from app.jobs where case_id = %s and kind = %s and status = 'queued' order by created_at limit 1",
        (case_id, SCORE_FOCUS),
    )
    waiting = await cur.fetchone()
    if waiting is not None:
        return uuid.UUID(str(waiting[0]))
    return await registry().enqueue(conn, case_id, SCORE_FOCUS)


async def queue_scoring(ctx: JobContext) -> None:
    """Called when a bundle finishes: queues scoring if the flag is on and the case has a confirmed focus. A failure
    here never fails the bundle; only the case id and the kind of error are logged."""
    try:
        async with ctx.transaction() as conn:
            if not await flags.is_enabled(conn, FLAG) or await current_focus_version(conn, ctx.case_id) is None:
                return
            await _queue_once(conn, ctx.case_id)
    except Exception as exc:
        log.warning("could not queue focus scoring for case %s: %s", ctx.case_id, type(exc).__name__)


async def score_focus(ctx: JobContext) -> None:
    services = current()
    async with ctx.transaction() as conn:
        if not await flags.is_enabled(conn, FLAG):
            return
        version = await current_focus_version(conn, ctx.case_id)
        if version is None:
            return
        terms = await accepted_terms(conn, ctx.case_id, version.version)
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        entries = await focus_repo.entries_to_score(conn, ctx.case_id)
        facts = await focus_repo.fact_words(conn, ctx.case_id)
        queries = focus.issue_queries(terms)
        vectors = await focus_repo.page_vectors(conn, ctx.case_id, services.embedder.model) if queries else {}
    similarity = await _similarities(vectors, queries, services, pack, who, ctx.case_id)  # no transaction is open
    rules = focus.Rules.from_pack(pack)
    by_page: dict[uuid.UUID, list[focus_repo.EntryRow]] = {}
    for row in entries:
        by_page.setdefault(row.page_id, []).append(row)
    pages = list(by_page)
    scored: list[focus.Scored] = []
    for start in range(0, len(pages), PAGES_PER_TRANSACTION):
        async with ctx.transaction() as conn:
            for page_id in pages[start : start + PAGES_PER_TRANSACTION]:
                words = await _open_words(conn, ctx.case_id, services, page_id)
                for row in by_page[page_id]:
                    entry = _entry(row, words, facts.get(page_id, ()))
                    scored.append(focus.score_entry(entry, terms, rules, similarity=similarity.get(page_id)))
        await ctx.progress(min(99, 100 * (start + PAGES_PER_TRANSACTION) // max(1, len(pages))), step="focus")
    async with ctx.transaction() as conn:
        latest = await current_focus_version(conn, ctx.case_id)
        if latest is not None and latest.id == version.id:  # else a newer version has its own job
            await focus_repo.store_scores(conn, ctx.case_id, version.id, scored)
    await ctx.progress(100, step="focus")


async def _open_words(
    conn: AsyncConnection, case_id: uuid.UUID, services: PipelineServices, page_id: uuid.UUID
) -> list[tuple[int, focus.Word]]:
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


def _entry(
    row: focus_repo.EntryRow,
    words: list[tuple[int, focus.Word]],
    facts: Any,
) -> focus.Entry:
    inside = tuple(w for n, w in words if row.first_n <= n <= row.last_n)
    ids = {w.word_id for w in inside}
    kinds = tuple(sorted({kind for kind, word_ids in facts if word_ids & ids}))
    return focus.Entry(
        entry_id=row.entry_id,
        page_id=row.page_id,
        kind=row.kind,
        source_type=row.source_type,
        ocr_confidence=row.ocr_confidence,
        handwriting=row.handwriting,
        unreadable=row.unreadable,
        words=inside,
        fact_kinds=kinds,
    )


async def _similarities(
    vectors: dict[uuid.UUID, tuple[float, ...]],
    queries: dict[Any, str],
    services: PipelineServices,
    pack: Any,
    who: Any,
    case_id: uuid.UUID,
) -> dict[uuid.UUID, float]:
    """How close each page is to the nearest issue, from the stored page vectors and one question per issue (its
    accepted terms, identifiers stripped first, rule 7). {} when there is nothing to compare, or when the embedder
    does not answer: the words alone decide then. Never raises, and uses no database connection."""
    if not queries or not vectors:
        return {}
    try:
        stripped = [
            pii.strip(text, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth) for text in queries.values()
        ]
        questions = await embed.embed_batches(services.embedder, stripped, queries=True)
    except Exception as exc:
        log.warning("focus similarity left out for case %s: %s", case_id, type(exc).__name__)
        return {}
    return {page_id: max(focus.cosine(q, vector) for q in questions) for page_id, vector in vectors.items()}
