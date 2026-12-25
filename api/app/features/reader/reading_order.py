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
    CoreReason,
    EntryRaise,
    FocusVersion,
    MatchedWords,
    core_entries,
    entry_bands,
    entry_raises,
    scoring_status,
    sorting_again,
)
from app.features.reader import repo
from app.features.reader.focus_schemas import EntriesMoved, Pile, ScoringState

PILES: tuple[Pile, ...] = get_args(Pile)  # in the order they are read


@dataclass(frozen=True)
class PlacedEntry:
    entry_id: uuid.UUID
    band: Pile
    score: float = 0.0
    matched: tuple[MatchedWords, ...] = ()
    core_reason: CoreReason | None = None  # set: it is in the must-read core, whatever its group
    raises: tuple[EntryRaise, ...] = ()

    @property
    def _place(self) -> tuple[int, float]:
        """In a group: the core, then those a search raised, then the rest; in each, the highest score first."""
        return (0 if self.core_reason else 1 if self.raises else 2, -self.score)


@dataclass(frozen=True)
class ReadingOrder:
    """With a status other than `ready` or `partial` it holds no entry: the reader shows page order."""

    status: ScoringState
    version: int | None
    counts: dict[str, int]
    core: tuple[uuid.UUID, ...] = ()
    entries: tuple[PlacedEntry, ...] = field(default=(), repr=False)  # in page order, those with no score last
    updating: bool = False  # the last finished order, while the same version is sorted again

    def by_page(self) -> list[PlacedEntry]:
        return list(self.entries)

    def in_core(self) -> list[PlacedEntry]:
        """The must-read core, in page order."""
        return [e for e in self.entries if e.core_reason]

    def in_pile(self, pile: Pile) -> list[PlacedEntry]:
        """One group with its part of the core. A stable sort: page order where nothing else tells two apart."""
        return sorted((e for e in self.entries if e.band == pile), key=lambda e: e._place)

    def going_on_from(self, after: uuid.UUID | None) -> list[PlacedEntry]:
        """Every entry once, from the one after `after`: the rest of its list, the other lists in order, then its own
        list up to it, itself last. An entry of the core counts in the core only. From the start when there is no such
        entry."""
        lists = [self.in_core(), *([e for e in self.in_pile(p) if not e.core_reason] for p in PILES)]
        for own in lists:
            at = next((i for i, e in enumerate(own) if e.entry_id == after), None)
            if at is not None:
                others = [e for other in lists if other is not own for e in other]
                return [*own[at + 1 :], *others, *own[: at + 1]]
        return [e for one in lists for e in one]


async def reading_order(conn: AsyncConnection, case_id: uuid.UUID) -> ReadingOrder:
    """The order of the case's current focus version, read through the focus contract as the person asking. While that
    version is sorted again, the last finished order is kept (`updating`); a first sort has none to keep."""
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
        return ReadingOrder(status=status, version=bands.version, counts={**bands.counts, "unsorted": 0})
    waiting = await repo.unsorted_entries(conn, case_id, bands.focus_version_id)
    must_read = {c.entry_id: c.reason for c in await core_entries(conn, case_id, bands.version)}
    raised: dict[uuid.UUID, list[EntryRaise]] = {}
    for found in await entry_raises(conn, case_id, bands.version):
        raised.setdefault(found.entry_id, []).append(found)
    entries = [
        PlacedEntry(
            r.entry_id,
            cast(Pile, r.band),
            r.score,
            r.matched,
            must_read.get(r.entry_id),
            tuple(raised.get(r.entry_id, ())),
        )
        for r in bands.rows
    ] + [PlacedEntry(e, "unsorted", raises=tuple(raised.get(e, ()))) for e in waiting]
    return ReadingOrder(
        status="partial" if waiting else "ready",  # those with no score yet are shown as their own group
        version=bands.version,
        counts={**bands.counts, "unsorted": len(waiting)},
        core=tuple(must_read),
        entries=tuple(entries),
        updating=updating,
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
