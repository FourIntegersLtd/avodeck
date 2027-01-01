"""The page manifest (ADR 0050 section 4): one row for every page of the case, what stops a signature, and the
statement of what was reviewed (decision 0039), all from the same rows.

Behind `PIPELINE_PROGRESSIVE_READY`. Everything about another slice comes from the shared contracts, in a number of
queries that does not grow with the number of pages (page regions are asked for once for each page the draft relies
on: the contract has no bulk read). A row holds ids, states, counts and codes only, never page text (rule 6).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict

from app.core.contracts import page_reviews, page_states
from app.core.contracts.fact_values import CryptoSource
from app.core.contracts.facts import citable_facts
from app.core.contracts.reading import (
    PageReadLog,
    PageReads,
    entry_read_page_ids,
    page_read_log,
    served_page_ids,
)
from app.core.contracts.reports import AFTER_SERVING_TYPES
from app.core.packs import MergedPack, default_library
from app.features.report.provenance import page_states as records_pages
from app.features.report.words import by_number, counted, manifest_word, page_ranges, word

NAMED = "named_expert"
READ = ("read", "read_via_entry")  # the named expert's statuses that count as read
OUTCOMES = ("legible", "partly_legible", "illegible", "no_relevant_information")

OpenedPages = Callable[[AsyncConnection, uuid.UUID, uuid.UUID], Awaitable[set[uuid.UUID]]]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class Eye(_Record):
    scope: str
    outcome: str
    by_named_expert: bool


class Row(_Record):
    page_id: uuid.UUID
    page_no: int
    state: str
    excluded: bool  # set aside: a confirmed copy, quarantined or replaced
    untyped: bool  # the computer could not read it and nobody has typed it in
    suggested_copy: bool
    relied: bool  # the draft cites a fact or prints a picture from it
    limitation: bool
    reads: dict[str, str]  # by role in the pack's `blind_read_duties`
    citable_facts: int
    late_facts: int
    acknowledgement_current: bool | None
    conflicts: int
    possible_duplicates: int
    incomplete: int
    regions: int  # unresolved regions, counted on relied pages only
    regions_open: int  # of those, with no disposition
    dispositions: dict[str, int]
    own_eyes: list[Eye]


class Manifest(_Record):
    case_id: uuid.UUID
    revision: int
    processing_state: str | None
    rows: list[Row]
    hash: str


class SigningItem(_Record):
    code: str
    count: int
    pages: list[int]


def rows_json(rows: Sequence[Row]) -> list[dict[str, object]]:
    return [r.model_dump(mode="json") for r in rows]


def _hash(rows: Sequence[Row]) -> str:
    return hashlib.sha256(json.dumps(rows_json(rows), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def named_reading(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    expert: uuid.UUID,
    reads: PageReadLog | None,
    numbers: dict[uuid.UUID, int],
    opened_pages: OpenedPages,
) -> tuple[set[uuid.UUID], set[uuid.UUID], set[uuid.UUID]]:
    """Of the pages in `numbers`: those the named expert has read, those of them read only through an entry, and
    those they opened."""
    if reads is None:
        return set(), set(), set()
    read = await reads.read_page_ids(conn, case_id, expert) & set(numbers)
    via_entry = await entry_read_page_ids(conn, case_id, expert) & read
    # a page read through an entry and later read page by page (or in the transcript) was read in full
    by_number_ = {no: pid for pid, no in numbers.items()}
    whole = {
        by_number_[r.page_no]
        for r in await page_read_log(conn, case_id)
        if r.person_id == expert and r.counts_for_citing and r.via != "entry" and r.page_no in by_number_
    }
    return read, via_entry - whole, await opened_pages(conn, case_id, expert)


async def _relied(conn: AsyncConnection, case_id: uuid.UUID, version_id: uuid.UUID | None) -> set[uuid.UUID]:
    """The pages `version_id` (else the newest draft) cites a fact from or prints a picture of."""
    if version_id is None:
        cur = await conn.execute(
            "select id from app.report_versions where case_id = %s and status = 'draft' and type <> all(%s)"
            " order by version_no desc limit 1",
            (case_id, list(AFTER_SERVING_TYPES)),
        )
        row = await cur.fetchone()
        if row is None:
            return set()
        version_id = row[0]
    cur = await conn.execute("select page_id from app.citations where report_version_id = %s", (version_id,))
    found = {r[0] for r in await cur.fetchall()}
    cur = await conn.execute("select clips from app.report_builds where report_version_id = %s", (version_id,))
    built = await cur.fetchone()
    figures = ((built[0] if built else None) or {}).get("figures", [])
    return found | {uuid.UUID(f["page_id"]) for f in figures}


async def build_manifest(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    *,
    version_id: uuid.UUID | None = None,
    pack: MergedPack | None = None,
    reads: PageReadLog | None = None,
    crypto: CryptoSource = None,
    facts: bool = True,  # False for the statement, which opens no fact: `citable_facts` is then 0 on every row
    opened_pages: OpenedPages = served_page_ids,
) -> Manifest:
    reads = reads if reads is not None else PageReads()
    revision = await page_states.current_revision(conn, case_id)
    cur = await conn.execute(
        "select named_expert_id, processing_state, jurisdiction, case_type, specialty from app.cases where id = %s",
        (case_id,),
    )
    case = await cur.fetchone()
    if case is None:
        raise LookupError("no such case")
    expert, processing, *codes = case
    if pack is None:
        pack = default_library().combine(*(str(c) for c in codes))
    pages = await page_states.page_states(conn, case_id)
    records = await records_pages(conn, case_id)
    numbers = {p.page_id: p.page_no for p in pages}
    read, via_entry, opened = await named_reading(conn, case_id, expert, reads, numbers, opened_pages)

    duties = [r for r in pack.blind_read_duties() if r != NAMED]
    others: dict[str, set[uuid.UUID]] = {role: set() for role in duties}
    if duties:
        cur = await conn.execute(
            "select person_id, case_role from app.case_members"
            " where case_id = %s and removed_at is null and case_role = any(%s)",
            (case_id, duties),
        )
        for member, role in await cur.fetchall():
            others[role] |= await reads.own_read_page_ids(conn, case_id, member)

    reviews = {r.page_id: r for r in await page_reviews.page_reviews(conn, case_id)}
    relied = await _relied(conn, case_id, version_id)
    found = await citable_facts(conn, case_id, reads, crypto) if facts else []
    citable = Counter(f.page_id for f in found)

    rows = []
    for page in pages:
        pid = page.page_id
        record = records[pid]
        review = reviews.get(pid)
        decided = {d.region_id: d.disposition for d in review.region_dispositions} if review else {}
        live = await page_states.page_regions(conn, pid) if pid in relied else []
        eyes = [
            Eye(scope=o.scope, outcome=o.outcome, by_named_expert=o.by_named_expert)
            for o in (review.own_eyes if review else [])
        ]
        status = "unread"
        if pid in read:
            status = "read_via_entry" if pid in via_entry else "read"
        elif pid in opened:
            status = "opened"
        dispositions = dict(sorted(Counter(str(d) for d in decided.values()).items()))
        rows.append(
            Row(
                page_id=pid,
                page_no=page.page_no,
                state=page.state,
                excluded=record.set_aside,
                untyped=record.untyped,
                suggested_copy=record.suggested_copy,
                relied=pid in relied,
                limitation=not record.set_aside
                and (
                    page.state == "failed"
                    or "unresolved_disclosed" in dispositions
                    or any(e.outcome in ("partly_legible", "illegible") for e in eyes)
                ),
                reads={NAMED: status} | {role: "read" if pid in others[role] else "unread" for role in duties},
                citable_facts=citable[pid],
                late_facts=len(review.late_facts) if review else 0,
                acknowledgement_current=review.acknowledgement_current if review else None,
                conflicts=len(review.conflicts) if review else 0,
                possible_duplicates=len(review.possible_duplicates) if review else 0,
                incomplete=len(review.incomplete) if review else 0,
                regions=len(live),
                regions_open=sum(1 for r in live if r.id not in decided),
                dispositions=dispositions,
                own_eyes=eyes,
            )
        )
    return Manifest(case_id=case_id, revision=revision.number, processing_state=processing, rows=rows, hash=_hash(rows))


def signable(manifest: Manifest) -> list[SigningItem]:
    """What still stops a signature; empty means it may be signed. Pages set aside are not waited for."""
    rows = [r for r in manifest.rows if not r.excluded]
    items: list[SigningItem] = []

    def add(code: str, found: list[tuple[int, int]]) -> None:
        if found:
            items.append(SigningItem(code=code, count=sum(n for _, n in found), pages=[p for p, _ in found]))

    waiting = [r.page_no for r in rows if r.state not in ("checked", "failed")]
    if waiting or manifest.processing_state != "ready":
        items.append(SigningItem(code="processing_incomplete", count=len(waiting), pages=waiting))
    add(
        "failed_page_unchecked",
        [
            (r.page_no, 1)
            for r in rows
            if r.state == "failed"
            and not any(e.scope == "page" and (e.by_named_expert or not r.relied) for e in r.own_eyes)
        ],
    )
    relied = [r for r in rows if r.relied]
    add("open_conflict", [(r.page_no, r.conflicts) for r in relied if r.conflicts])
    add("open_duplicate", [(r.page_no, r.possible_duplicates) for r in relied if r.possible_duplicates])
    add("open_incomplete", [(r.page_no, r.incomplete) for r in relied if r.incomplete])
    add(
        "late_facts_unacknowledged",
        [
            (r.page_no, max(r.late_facts, 1))
            for r in rows
            if r.reads[NAMED] in READ and (r.late_facts or r.acknowledgement_current is False)
        ],
    )
    add("region_undecided", [(r.page_no, r.regions_open) for r in relied if r.regions_open])
    return items


def statement(manifest: Manifest, language: str) -> tuple[list[str], list[str]]:
    """Decision 0039's statement from the manifest alone: the opening lines, and the lists of page numbers that
    close the appendix. Counts and page numbers; no opinion."""
    every = manifest.rows
    rows = [r for r in every if not r.excluded]
    status = {r.page_no: r.reads[NAMED] for r in rows}
    read = [n for n, s in status.items() if s in READ]
    via_entry = [n for n, s in status.items() if s == "read_via_entry"]
    unreadable = [r.page_no for r in rows if r.untyped and r.reads[NAMED] not in READ]
    opened = [r.page_no for r in rows if not r.untyped and r.reads[NAMED] == "opened"]
    unopened = [r.page_no for r in rows if not r.untyped and r.reads[NAMED] == "unread"]

    total = counted(language, "page", len(every))
    aside = len(every) - len(rows)
    set_aside = word(language, "scope_set_aside", n=counted(language, "page", aside)) if aside else ""
    if via_entry or opened or unopened or unreadable:
        full = counted(language, "page", len(read) - len(via_entry))
        head = word(language, "scope_records", total=total, aside=set_aside, read=full)
        if via_entry:
            head += word(language, "scope_via_entry", via=counted(language, "page", len(via_entry)))
        if opened:
            head += word(
                language,
                "scope_opened_unread",
                opened=counted(language, "page", len(opened)),
                them=by_number(language, "them", len(opened)),
                listed=by_number(language, "listed", len(opened)),
            )
        for key, name, found in (
            ("scope_not_opened", "unopened", unopened),
            ("scope_not_readable", "unreadable", unreadable),
        ):
            if found:
                values = {
                    name: counted(language, "page", len(found)),
                    "listed": by_number(language, "listed", len(found)),
                }
                head += word(language, key, **values)
    elif aside:
        head = word(language, "scope_all_read_aside", total=total, aside=set_aside)
    else:
        head = word(language, "scope_all_read", total=total)
    copies = sum(1 for r in rows if r.suggested_copy)
    if copies:
        head += word(language, "scope_suggested_copies", n=copies)

    processed = sum(1 for r in rows if r.state == "checked")
    lines = [
        head,
        manifest_word(
            language,
            "scope_processed",
            processed=counted(language, "page", processed),
            read=counted(language, "page", len(read)),
        ),
    ]
    for named, key in ((True, "scope_eye_expert"), (False, "scope_eye_other")):
        for outcome in OUTCOMES:
            found = [
                r.page_no for r in rows if any(e.by_named_expert is named and e.outcome == outcome for e in r.own_eyes)
            ]
            if found:
                lines.append(
                    manifest_word(
                        language, key, outcome=manifest_word(language, f"outcome_{outcome}"), pages=page_ranges(found)
                    )
                )
    failed = [r.page_no for r in rows if r.state == "failed"]
    if failed:
        lines.append(manifest_word(language, "scope_failed", pages=page_ranges(failed)))
    disclosed = {r.page_no: r.dispositions.get("unresolved_disclosed", 0) for r in rows}
    if any(disclosed.values()):
        lines.append(
            manifest_word(
                language,
                "scope_regions",
                n=sum(disclosed.values()),
                pages=page_ranges([n for n, count in disclosed.items() if count]),
            )
        )

    tail = [
        word(language, key, pages=page_ranges(found))
        for key, found in (
            ("scope_opened_not_read", opened),
            ("scope_unopened", unopened),
            ("scope_unreadable", unreadable),
        )
        if found
    ]
    return lines, tail


def statement_lines(manifest: Manifest, language: str) -> list[str]:
    head, tail = statement(manifest, language)
    return [*head, *tail]
