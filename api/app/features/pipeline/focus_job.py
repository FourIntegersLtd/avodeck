"""The `score_focus` job: sorts each record entry into a pile for the case's confirmed focus (decisions 0039 and 0048).

It runs only while focused review is on for the case (the `focus_filter` flag AND the expert's choice, read with
`on_for_case`) and the case has a confirmed focus version, and scores the newest version. Switching a case off writes
and deletes nothing here: the rows stay, and the job does nothing until it is on again. It opens each page's words in
the worker, scores the page's entries with `pipeline/focus.py`, and stores band, score and word ids per entry; the
words are dropped as soon as the page is scored and are never logged.

The meaning search has two forms, and the version's `meaning_by_entry` says which one it froze. Per entry
(`focus_meaning.py`): each entry's own vector is made if it is missing, and the closest entries to each question are
raised by rank. Whole page (versions confirmed before it): a page close to an issue is `possible`, only when the
embedder answers and the stored page vectors come from the same model. When neither answers the other searches decide.

Each search (route) leaves a run record beside the scores (decision 0048): `ran`, `partial` (some entries could not be
looked at), `failed` (none could) or `off` (not in the version's routes, or nothing to look for), with the counts, so a
meaning search that did not answer is stated and not only logged. A route the version froze and that is still `off` had
nothing to look for: the codes or the rules search when the pack lists none for the case's topics. What a route raised
replaces that route's earlier raises for the entries it looked at and nothing else: a failed run removes nothing and
lowers no entry.

The AI read is a job of its own (`focus_read_job.py`), because it asks only about what no search here raised. When the
version froze `ai_read`, this job writes that search's run record from what is stored: the entries still to ask about
are not covered, so a read job that dies leaves a search that says `failed` or `partial`, never a failed sort. It
queues the read job in the same transaction when the flag is on and an entry is still to be asked about; with the flag
off it records `off`. What the AI read raised in an earlier sort of the version stays raised.

Queued by `enqueue_focus_scoring` (slice C calls it when the expert confirms a focus) and by `queue_scoring` when a
bundle finishes, or entries are split, and the case already has a confirmed focus. One job waits per case: queueing
again while one is still waiting returns it. Rerunning is safe: rows are updated in place.

The scores are written in one transaction at the end, and only if the version scored is still the newest. A run that
fails part way therefore leaves no half-finished piles, and the embedder is asked with no transaction open.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Collection
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

from psycopg import AsyncConnection

from app.core.ai import embed, pii
from app.core.contracts.focus import (
    SCORE_FOCUS,
    RouteKey,
    RouteRun,
    RouteStatus,
    accepted_terms,
    current_focus_version,
    enabled_routes,
    focus_index_date,
    focus_issues,
    on_for_case,
    queue_focus_reading,
    queue_focus_scoring,
    version_settings,
)
from app.core.jobs import JobContext
from app.features.pipeline import (
    entry_embeddings,
    focus,
    focus_codes,
    focus_meaning,
    focus_raises_repo,
    focus_read_repo,
    focus_repo,
    focus_rule_route,
    repo,
)
from app.features.pipeline.focus_search import EntrySearch, RankedSearch
from app.features.pipeline.focus_text import PageWords, words_of
from app.features.pipeline.focus_text import open_words as _open_words
from app.features.pipeline.wiring import PipelineServices, current, registry

log = logging.getLogger(__name__)

__all__ = ["SCORE_FOCUS", "enqueue_focus_scoring", "queue_scoring", "score_focus"]

PAGES_PER_TRANSACTION = 20


async def enqueue_focus_scoring(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID
) -> uuid.UUID | None:
    """Queues scoring for a case's focus; None while focused review is off for the case
    (the flag or the expert's choice). The job scores the newest
    confirmed version, so a version confirmed after this call is scored too. Used by the setup slice when the expert
    confirms the issues, on the caller's connection."""
    if not await on_for_case(conn, case_id):
        return None
    return await queue_focus_scoring(conn, case_id, registry())


async def queue_scoring(ctx: JobContext) -> None:
    """Called when a bundle finishes: queues scoring if focused review is on for the case and it has a confirmed
    focus. A failure here never fails the bundle; only the case id and the kind of error are logged."""
    try:
        async with ctx.transaction() as conn:
            if not await on_for_case(conn, ctx.case_id) or await current_focus_version(conn, ctx.case_id) is None:
                return
            await queue_focus_scoring(conn, ctx.case_id, registry())
    except Exception as exc:
        log.warning("could not queue focus scoring for case %s: %s", ctx.case_id, type(exc).__name__)


async def score_focus(ctx: JobContext) -> None:
    services = current()
    async with ctx.transaction() as conn:
        if not await on_for_case(conn, ctx.case_id):
            return
        version = await current_focus_version(conn, ctx.case_id)
        if version is None:
            return
        settings = await version_settings(conn, ctx.case_id, version.version)
        assert settings is not None  # the version was read in this transaction
        terms = await accepted_terms(conn, ctx.case_id, version.version)
        index_date = await focus_index_date(conn, ctx.case_id, version.version)
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        entries = await focus_repo.entries_to_score(conn, ctx.case_id)
        facts = await focus_repo.fact_words(conn, ctx.case_id)
        routes = set(settings.routes)
        topics = {t.topic_key for t in terms if t.topic_key is not None}
        by_rules = _rules(routes, pack, topics, ctx.case_id)
        read = await focus_repo.entry_facts(conn, ctx.case_id) if by_rules.covered is not None else {}
        by_entry = "meaning" in routes and settings.meaning_by_entry
        issues = await focus_issues(conn, ctx.case_id, version.version) if by_entry else []
        queries = focus.issue_queries(terms) if "meaning" in routes and not by_entry else {}
        vectors = await focus_repo.page_vectors(conn, ctx.case_id, services.embedder.model) if queries else {}
    meaning_started = datetime.now(UTC)
    similarity = await _similarities(vectors, queries, services, pack, who, ctx.case_id)  # no transaction is open
    words_started = datetime.now(UTC)
    rules, search, by_words = (
        focus.Rules.from_pack(pack),
        focus.Search.from_pack(pack),
        "words" in routes and bool(terms),
    )
    searches = [_codes(routes, pack, topics, ctx.case_id), by_rules]
    if by_entry:
        asked = focus_meaning.questions(pack, sorted(topics), [issue.text for issue in issues])
        searches.append(await _meaning(ctx, services, pack, who, entries, asked, meaning_started))
    by_page: dict[uuid.UUID, list[focus_repo.EntryRow]] = {}
    for row in entries:
        by_page.setdefault(row.page_id, []).append(row)
    pages = list(by_page)
    scored: list[focus.Scored] = []
    with_words: set[uuid.UUID] = set()
    for start in range(0, len(pages), PAGES_PER_TRANSACTION):
        async with ctx.transaction() as conn:
            for page_id in pages[start : start + PAGES_PER_TRANSACTION]:
                words = await _open_words(conn, ctx.case_id, services, page_id)
                for row in by_page[page_id]:
                    entry = _entry(row, words, facts.get(page_id, ()), read.get(page_id, ()))
                    if entry.words:
                        with_words.add(row.entry_id)
                    scored.append(
                        focus.score_entry(
                            entry,
                            terms,
                            rules,
                            similarity=similarity.get(page_id),
                            index_date=index_date,
                            period=settings.period,
                            search=search,
                            by_words=by_words,
                            raised=[found for each in searches for found in each.raises(entry)],
                        )
                    )
        await ctx.progress(min(99, 100 * (start + PAGES_PER_TRANSACTION) // max(1, len(pages))), step="focus")
    for each in searches:
        each.report_errors(ctx.case_id)
    everything = {row.entry_id for row in entries}
    with_vector = {row.entry_id for row in entries if row.page_id in similarity}
    runs = [
        _run("words", scored, everything, with_words if by_words else None, words_started),
        *(_run(s.route, scored, everything, s.covered, s.started_at) for s in searches if s.route in routes),
    ]
    if not by_entry:
        runs.append(
            _run("meaning", scored, everything, with_vector if queries else None, meaning_started, words_started)
        )
    async with ctx.transaction() as conn:
        latest = await current_focus_version(conn, ctx.case_id)
        if latest is not None and latest.id == version.id:  # else a newer version has its own job
            looked = [each.covered for each in searches if each.covered is not None] + (
                [with_vector] if queries else []
            )
            left_out = {i for i in everything if any(i not in each for each in looked)}
            left_out |= await focus_raises_repo.raised_by(conn, version.id, "ai_read")
            if left_out:
                before = await focus_repo.possible_scores(conn, version.id, left_out)
                scored = [_kept(each, before) for each in scored]
            await focus_repo.store_scores(conn, ctx.case_id, version.id, scored)
            if by_words:
                await focus_raises_repo.replace_raises(conn, ctx.case_id, version.id, "words", scored, with_words)
            for each in searches:
                if each.covered:
                    await focus_raises_repo.replace_raises(
                        conn,
                        ctx.case_id,
                        version.id,
                        each.route,
                        scored,
                        each.covered,
                        model_id=each.model_id,
                    )
            if queries:
                await focus_raises_repo.replace_raises(
                    conn, ctx.case_id, version.id, "meaning", scored, with_vector, model_id=services.embedder.model
                )
            if "ai_read" in routes:
                asked_now = "ai_read" in await enabled_routes(conn, ctx.case_id)
                run = await focus_read_repo.run_of(conn, ctx.case_id, version.id, words_started, asked=asked_now)
                runs.append(run)
                if asked_now and run.not_covered:
                    await queue_focus_reading(conn, ctx.case_id, registry())
            await focus_raises_repo.store_runs(
                conn, ctx.case_id, version.id, runs, pack_versions=pack.versions, rule_set=settings.rule_set
            )
    await ctx.progress(100, step="focus")


def _codes(routes: Collection[RouteKey], pack: Any, topics: Collection[str], case_id: uuid.UUID) -> EntrySearch:
    search = focus_codes.CodeSearch.from_pack(pack, topics) if "codes" in routes else None
    if search is None and "codes" in routes:
        log.info("codes search not run for case %s: %s", case_id, focus_codes.NO_LIST)
    return EntrySearch("codes", search.raises if search else None)


def _rules(routes: Collection[RouteKey], pack: Any, topics: Collection[str], case_id: uuid.UUID) -> EntrySearch:
    search = focus_rule_route.RuleSearch.from_pack(pack, topics) if "rules" in routes else None
    if search is None and "rules" in routes:
        log.info("rules search not run for case %s: %s", case_id, focus_rule_route.NO_RULES)
    return EntrySearch("rules", search.raises if search else None)


async def _meaning(
    ctx: JobContext,
    services: PipelineServices,
    pack: Any,
    who: Any,
    entries: list[focus_repo.EntryRow],
    asked: list[focus_meaning.Question],
    started_at: datetime,
) -> RankedSearch:
    """The meaning search per entry. The questions are embedded first (identifiers stripped, rule 7): without them
    there is nothing to compare, the search covers no entry and its run is recorded as failed."""
    model = services.embedder.model
    vectors: dict[uuid.UUID, entry_embeddings.Vector] = {}
    found: dict[uuid.UUID, tuple[focus.Raise, ...]] = {}
    try:
        stripped = [pii.strip(q.text, pack=pack, names=who.names, dates_of_birth=who.dates_of_birth) for q in asked]
        questions = await embed.embed_batches(services.embedder, stripped, queries=True)
    except Exception as exc:
        log.warning("focus questions could not be embedded for case %s: %s", ctx.case_id, type(exc).__name__)
    else:
        async with ctx.transaction() as conn:
            have = await entry_embeddings.stored(conn, ctx.case_id, model)
        vectors = await entry_embeddings.fill(ctx, services, pack, who, entries, have)
        found = focus_meaning.raises(list(zip(asked, questions, strict=True)), vectors)
    return RankedSearch("meaning", found, vectors, started_at=started_at, model_id=model)


def _run(
    route: RouteKey,
    scored: list[focus.Scored],
    everything: Collection[uuid.UUID],
    covered: Collection[uuid.UUID] | None,
    started_at: datetime,
    finished_at: datetime | None = None,
) -> RouteRun:
    """The record of one route. `covered`: the entries it could look at; None when it was off. A bundle with no
    entries leaves nothing out, so the route ran."""
    finished_at = finished_at or datetime.now(UTC)
    if covered is None:
        return RouteRun(route=route, status="off", started_at=started_at, finished_at=finished_at)
    missed = len(everything) - len(covered)
    status: RouteStatus = "ran" if not missed else "partial" if covered else "failed"
    return RouteRun(
        route=route,
        status=status,
        considered=len(covered),
        raised=sum(1 for each in scored if any(found.route == route for found in each.raises)),
        not_covered=missed,
        started_at=started_at,
        finished_at=finished_at,
    )


def _kept(scored: focus.Scored, before: dict[uuid.UUID, float]) -> focus.Scored:
    """An entry an earlier sort of the same version made `possible` stays so when one of this sort's searches could not
    look at it: a search that failed never lowers an entry."""
    if scored.band != focus.NONE or scored.entry_id not in before:
        return scored
    return replace(scored, band=focus.POSSIBLE, score=before[cast(uuid.UUID, scored.entry_id)])


def _entry(
    row: focus_repo.EntryRow,
    words: PageWords,
    facts: Any,
    read: Collection[focus.EntryFact],
) -> focus.Entry:
    inside = words_of(row, words)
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
        event_date=row.event_date,
        facts=tuple(fact for fact in read if ids.intersection(fact.word_ids)),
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
