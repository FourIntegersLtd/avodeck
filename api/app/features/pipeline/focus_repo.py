"""SQL for focused review's scores (`entry_focus_scores`, migrations 0148 and 0154, decisions 0039 and 0048).

Reads what scoring needs (entries with their page's facts, sealed words and stored embeddings) and writes one row per
(entry, focus version). Rows hold ids and numbers, never page text (rule 6): this module returns sealed bytes for the
job to open, and writes only bands, scores and word ids.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.set_aside import not_set_aside_sql, set_aside_sql
from app.features.pipeline.focus import BANDS, EntryFact, Hit, Scored, Stored


@dataclass(frozen=True)
class EntryRow:
    entry_id: uuid.UUID
    page_id: uuid.UUID
    kind: str
    first_n: int
    last_n: int
    source_type: str | None
    ocr_confidence: float | None
    handwriting: bool
    unreadable: bool
    event_date: date | None = None
    set_aside: bool = False  # sorted like any other, but not counted while its page is set aside


@dataclass(frozen=True)
class SealedWord:
    n: int
    word_id: str
    sealed: bytes


@dataclass(frozen=True)
class BandRow:
    entry_id: uuid.UUID
    band: str
    score: float
    matched: list[dict[str, Any]]


@dataclass(frozen=True)
class EntryBands:
    """How many entries sit in each pile for one focus version, and the rows themselves. `complete` is true only when
    every entry of the case's reading set (pages not set aside) has a row for the version: while it is false, some
    entries have no pile yet and the counts are not the whole picture."""

    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(BANDS, 0))
    rows: list[BandRow] = field(default_factory=list)
    complete: bool = False


async def entries_to_score(conn: AsyncConnection, case_id: uuid.UUID) -> list[EntryRow]:
    """Every entry of the case's bundle on a page that is not quarantined, in page order. One on a copy or a replaced
    page is sorted too, and marked `set_aside`: when the page comes back its place is already there."""
    cur = await conn.execute(
        "select e.id, e.page_id, e.kind, e.first_n, e.last_n, p.source_type, p.ocr_confidence, p.handwriting,"
        f" p.unreadable, e.event_date, {set_aside_sql('p')}"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined"
        " order by p.bundle_page_no, e.first_n",
        (case_id,),
    )
    return [
        EntryRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7]), bool(r[8]), r[9], bool(r[10]))
        for r in await cur.fetchall()
    ]


async def sealed_words(conn: AsyncConnection, page_id: uuid.UUID) -> list[SealedWord]:
    cur = await conn.execute("select n, word_id, text from app.ocr_words where page_id = %s order by n", (page_id,))
    return [SealedWord(r[0], r[1], bytes(r[2])) for r in await cur.fetchall()]


async def fact_words(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, list[tuple[str, frozenset[str]]]]:
    """For each page, the kind and word ids of each fact read on it (so an entry's fact kinds are the kinds whose
    words fall inside the entry)."""
    cur = await conn.execute(
        "select page_id, kind, word_ids from app.facts where case_id = %s and status <> 'rejected'", (case_id,)
    )
    out: dict[uuid.UUID, list[tuple[str, frozenset[str]]]] = {}
    for page_id, kind, word_ids in await cur.fetchall():
        out.setdefault(page_id, []).append((kind, frozenset(word_ids or ())))
    return out


async def entry_facts(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, list[EntryFact]]:
    """For each page, the facts read on it with their fields, for the rules search. Rejected ones are left out."""
    cur = await conn.execute(
        "select page_id, kind, fields, word_ids from app.facts where case_id = %s and status <> 'rejected'"
        " order by page_id, id",
        (case_id,),
    )
    out: dict[uuid.UUID, list[EntryFact]] = {}
    for page_id, kind, fields, word_ids in await cur.fetchall():
        out.setdefault(page_id, []).append(EntryFact(kind, fields or {}, tuple(word_ids or ())))
    return out


async def page_vectors(conn: AsyncConnection, case_id: uuid.UUID, model: str) -> dict[uuid.UUID, tuple[float, ...]]:
    """The stored embedding of each page of the case's bundle made by `model` (pages embedded by another model are left
    out: their vectors are not comparable)."""
    cur = await conn.execute(
        "select e.page_id, e.embedding::text from app.page_embeddings e"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and e.model = %s",
        (case_id, model),
    )
    return {
        page_id: tuple(float(v) for v in text.strip("[]").split(",") if v) for page_id, text in await cur.fetchall()
    }


async def store_scores(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, scored: list[Scored]
) -> None:
    """One row per entry for this version, written in one statement; a second run changes only what changed. An entry
    that no longer exists (a card split while the job ran) is skipped: the job that follows the split scores its
    pieces."""
    if not scored:
        return
    matched = [
        json.dumps(
            [{"term_id": str(h.term_id), "page_id": str(h.page_id), "word_ids": list(h.word_ids)} for h in each.matched]
        )
        for each in scored
    ]
    await conn.execute(
        "insert into app.entry_focus_scores"
        " (entry_id, case_id, focus_version_id, band, score, matched, core, core_reason)"
        " select t.entry_id, %s, %s, t.band, t.score, t.matched::jsonb, t.core_reason is not null, t.core_reason"
        " from unnest(%s::uuid[], %s::text[], %s::real[], %s::text[], %s::text[])"
        " as t(entry_id, band, score, matched, core_reason)"
        " join app.record_entries e on e.id = t.entry_id"
        " on conflict (entry_id, focus_version_id) do update set band = excluded.band, score = excluded.score,"
        " matched = excluded.matched, core = excluded.core, core_reason = excluded.core_reason"
        " where (app.entry_focus_scores.band, app.entry_focus_scores.score, app.entry_focus_scores.matched,"
        " app.entry_focus_scores.core_reason)"
        " is distinct from (excluded.band, excluded.score, excluded.matched, excluded.core_reason)",
        (
            case_id,
            focus_version_id,
            [each.entry_id for each in scored],
            [each.band for each in scored],
            [each.score for each in scored],
            matched,
            [each.core_reason for each in scored],
        ),
    )


async def stored_scores(conn: AsyncConnection, focus_version_id: uuid.UUID) -> dict[uuid.UUID, Stored]:
    """What the last sort of the version stored for each entry."""
    cur = await conn.execute(
        "select entry_id, band, score, matched, core_reason from app.entry_focus_scores where focus_version_id = %s",
        (focus_version_id,),
    )
    return {
        entry_id: Stored(
            band,
            float(score),
            tuple(Hit(uuid.UUID(m["term_id"]), uuid.UUID(m["page_id"]), tuple(m["word_ids"])) for m in matched),
            core_reason,
        )
        for entry_id, band, score, matched, core_reason in await cur.fetchall()
    }


async def unmoved(conn: AsyncConnection, rows: Sequence[EntryRow]) -> set[uuid.UUID]:
    """Which of these entries still hold the words they held when they were read. They are held that way until the
    transaction ends, so nothing is stored for words that move to another entry meanwhile."""
    cur = await conn.execute(
        "select e.id from unnest(%s::uuid[], %s::uuid[], %s::int[], %s::int[]) as r(id, page_id, first_n, last_n)"
        " join app.record_entries e on e.id = r.id and e.page_id = r.page_id and e.first_n = r.first_n"
        " and e.last_n = r.last_n order by e.page_id, e.first_n for share of e",
        ([r.entry_id for r in rows], [r.page_id for r in rows], [r.first_n for r in rows], [r.last_n for r in rows]),
    )
    return {row[0] for row in await cur.fetchall()}


async def entry_bands(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> EntryBands:
    """The piles for a focus version: a count for each of the five bands (zero when empty) and every row, in page
    order, for entries on pages that are not set aside. `complete` says whether every such entry has a row. Runs under
    row-level security, so a person who cannot see the case's content gets nothing (and `complete` stays false)."""
    cur = await conn.execute(
        "select s.entry_id, s.band, s.score, s.matched from app.entry_focus_scores s"
        " join app.record_entries e on e.id = s.entry_id join app.pages p on p.id = e.page_id"
        " where s.case_id = %s and s.focus_version_id = %s and "
        + not_set_aside_sql("p")
        + " order by p.bundle_page_no, e.first_n",
        (case_id, focus_version_id),
    )
    rows = [BandRow(r[0], r[1], float(r[2]), list(r[3])) for r in await cur.fetchall()]
    counts = dict.fromkeys(BANDS, 0)
    for row in rows:
        counts[row.band] += 1
    cur = await conn.execute(
        "select exists (select 1 from app.cases where id = %s) and not exists ("
        " select 1 from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and "
        + not_set_aside_sql("p")
        + " and not exists (select 1 from app.entry_focus_scores s"
        " where s.entry_id = e.id and s.focus_version_id = %s))",
        (case_id, case_id, focus_version_id),
    )
    done = await cur.fetchone()
    return EntryBands(counts=counts, rows=rows, complete=bool(done and done[0]))
