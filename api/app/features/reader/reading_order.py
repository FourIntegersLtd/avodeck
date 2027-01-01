"""Slice B, focused review (decision 0048): the order the records are to be read in, in one place.

The lists the expert sees and "the next entry" are both cut from it, so they cannot disagree. It orders and names;
it leaves nothing out: every entry is in exactly one group, and those with no score yet are a group of their own.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import cast, get_args

from psycopg import AsyncConnection

from app.core.contracts.focus import (
    LEVELS,
    EntryRaise,
    FocusVersion,
    MatchedWords,
    core_entries,
    entry_bands,
    entry_priorities,
    entry_raises,
    scoring_status,
    sorting_again,
)
from app.core.contracts.review_obligations import ledger_state, open_obligations
from app.features.reader import repo
from app.features.reader.focus_schemas import EntriesMoved, Pile, ScoringState

PILES: tuple[Pile, ...] = get_args(Pile)  # the groups of a sort, as `entries_moved` counts them


@dataclass(frozen=True)
class PlacedEntry:
    """One entry, or (`entry_id` None) a page to be read that has no entry to stand for it."""

    entry_id: uuid.UUID | None
    page_id: uuid.UUID
    page_no: int
    section_position: int
    to_read: bool
    sort_order: int = 1  # the pack's level of what was found; 1 for all that are to be read, so none is told apart
    first_n: int = 0
    matched: tuple[MatchedWords, ...] = ()
    raises: tuple[EntryRaise, ...] = ()

    @property
    def _place(self) -> tuple[bool, int, int, int]:
        """To be read first, in bundle order; then the rest by level, in bundle order. Nothing else orders them: any
        other key would tell something of why an entry is where it is before its page is read."""
        return (not self.to_read, self.sort_order, self.page_no, self.first_n)


@dataclass(frozen=True)
class ReadingOrder:
    """With a status other than `ready` or `partial` it holds no entry: the reader shows page order."""

    status: ScoringState
    version: int | None
    entries: tuple[PlacedEntry, ...] = field(default=(), repr=False)  # in the order they are read
    updating: bool = False  # the last finished order, while the same version is sorted again
    checking: bool = False  # the pages are not all reconciled, so what is to be read may still grow

    @property
    def counts(self) -> dict[str, int]:
        owed = sum(e.to_read for e in self.entries)
        return {"to_read": owed, "other": len(self.entries) - owed}

    def in_list(self, name: str) -> list[PlacedEntry]:
        return [e for e in self.entries if e.to_read == (name == "to_read")]

    def going_on_from(self, after: uuid.UUID | None) -> list[PlacedEntry]:
        """Every entry once, going on from `after`, itself last: what is still to be read first, from the one standing
        after it, then the rest in order from after it. Reading a page moves it out of "to read", so the walk goes by
        where pages stand and never starts from the list `after` has just left. From the start when there is no such
        entry."""
        at = next((e for e in self.entries if after is not None and e.entry_id == after), None)
        if at is None:
            return list(self.entries)
        here = (at.page_no, at.first_n)
        owed = sorted(
            (e for e in self.entries if e.to_read and e is not at), key=lambda e: (e.page_no, e.first_n) < here
        )
        rest = [e for e in self.entries if not e.to_read]
        if at in rest:
            n = rest.index(at)
            rest = [*rest[n + 1 :], *rest[:n]]
        return [*owed, *rest, at]


async def _pages_of(
    conn: AsyncConnection, case_id: uuid.UUID, entry_ids: list[uuid.UUID], owed: set[uuid.UUID]
) -> tuple[dict[uuid.UUID, tuple[uuid.UUID, int, int, int]], dict[uuid.UUID, tuple[int, int]]]:
    """Where each entry stands (page, its number, its place in its document, first word), and the number and place of
    each owed page."""
    placed = (
        "with placed as (select id, bundle_page_no, quarantined,"
        " row_number() over (partition by document_id order by bundle_page_no) as position from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s)) "
    )
    cur = await conn.execute(
        placed + "select e.id, p.id, p.bundle_page_no, p.position, e.first_n from app.record_entries e"
        " join placed p on p.id = e.page_id where e.id = any(%s)",
        (case_id, entry_ids),
    )
    entries = {r[0]: (r[1], r[2], r[3], r[4]) for r in await cur.fetchall()}
    cur = await conn.execute(
        placed + "select id, bundle_page_no, position from placed where id = any(%s) and not quarantined",
        (case_id, list(owed)),
    )
    return entries, {r[0]: (r[1], r[2]) for r in await cur.fetchall()}


async def reading_order(conn: AsyncConnection, case_id: uuid.UUID) -> ReadingOrder:
    """The order of the case's current focus version, read through the focus contract as the person asking. To be read
    is what has an open obligation; every other entry is in the other list. While the version is sorted again, the
    last finished order is kept (`updating`); a first sort has none to keep."""
    status = await scoring_status(conn, case_id)
    updating = status == "scoring" and await sorting_again(conn, case_id)
    bands = await entry_bands(conn, case_id)
    if not bands.rows:  # asked again: a version confirmed since then has no order yet, and must not pass for one
        status, updating = await scoring_status(conn, case_id), False
        if status == "ready":  # the first sort ended since the order was read: read it once more
            asked_about = bands.focus_version_id
            bands = await entry_bands(conn, case_id)
            if not bands.rows and bands.focus_version_id != asked_about:
                status = "scoring"
    if (status != "ready" and not updating) or bands.focus_version_id is None:
        return ReadingOrder(status=status, version=bands.version)
    waiting = await repo.unsorted_entries(conn, case_id, bands.focus_version_id)
    raised: dict[uuid.UUID, list[EntryRaise]] = {}
    for found in await entry_raises(conn, case_id, bands.version):
        raised.setdefault(found.entry_id, []).append(found)
    levels = await entry_priorities(conn, case_id, bands.version)
    matched = {r.entry_id: r.matched for r in bands.rows}
    owed = {o.page_id for o in await open_obligations(conn, case_id)}
    where, owed_pages = await _pages_of(conn, case_id, [*matched, *waiting], owed)
    entries = [
        PlacedEntry(
            entry_id,
            page_id,
            page_no,
            position,
            page_id in owed,
            1 if page_id in owed else levels.get(entry_id, LEVELS),
            first_n,
            matched.get(entry_id, ()),
            tuple(raised.get(entry_id, ())),
        )
        for entry_id, (page_id, page_no, position, first_n) in where.items()
    ]
    listed = {e.page_id for e in entries}
    entries += [
        PlacedEntry(None, page_id, page_no, position, True)
        for page_id, (page_no, position) in owed_pages.items()
        if page_id not in listed
    ]
    return ReadingOrder(
        status="partial" if waiting else "ready",  # those with no score yet are on the last level until they have one
        version=bands.version,
        entries=tuple(sorted(entries, key=lambda e: e._place)),
        updating=updating,
        checking=not await ledger_state(conn, case_id),
    )


async def _groups(conn: AsyncConnection, case_id: uuid.UUID, version: int) -> dict[uuid.UUID, tuple[int, bool]]:
    """Where `version` put each entry it sorted: its group's place in the order they are read, and whether it is in the
    must-read core. An entry of the core has a group of its own too, and the count beside that group includes it."""
    must_read = {c.entry_id for c in await core_entries(conn, case_id, version)}
    rows = (await entry_bands(conn, case_id, version)).rows
    return {r.entry_id: (PILES.index(cast(Pile, r.band)), r.entry_id in must_read) for r in rows}


async def entries_moved(conn: AsyncConnection, case_id: uuid.UUID, current: FocusVersion) -> EntriesMoved | None:
    """How many entries the sort of the `current` version put in an earlier and in a later group than the last sort
    before it, and how many joined and left the must-read core. The core is counted apart, so that the moves agree with
    the counts beside the groups.

    None while it is not finished or has entries it has not sorted yet (where they go is not known), and when
    no version before it was sorted. An entry only one of the two had has not moved."""
    if current.version == 1 or await scoring_status(conn, case_id) != "ready":
        return None
    if await repo.unsorted_entries(conn, case_id, current.id):
        return None
    now = await _groups(conn, case_id, current.version)
    for earlier in range(current.version - 1, 0, -1):
        if before := await _groups(conn, case_id, earlier):
            both = [(was, now[e]) for e, was in before.items() if e in now]
            core_before = {e for e, (_, core) in before.items() if core}
            core_now = {e for e, (_, core) in now.items() if core}
            return EntriesMoved(
                earlier=sum(new < old for (old, _), (new, _) in both),
                later=sum(new > old for (old, _), (new, _) in both),
                core_joined=len(core_now - core_before),
                core_left=len(core_before - core_now),
                added=len(now.keys() - before.keys()),
            )
    return None
