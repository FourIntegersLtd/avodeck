"""The facts of a focused review that the "What I reviewed" appendix states (decision 0048): the "Must read in full"
list, the entries opened and not opened, how each search went, the spot checks of earlier versions and what a sample
does not show.

Counts, dates and pack keys only. Nothing here is a percentage or says how well the searches work, and AI is named
only when a search that uses it ran. The words are `words.py`'s, in the pack's language.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from psycopg import AsyncConnection

from app.core.contracts import focus
from app.core.contracts.record_entries import checked_date_entries, entries_for_case, entries_unread_pages
from app.core.packs import MergedPack
from app.features.report.words import counted, long_date, page_ranges, word


@dataclass(frozen=True)
class EntryOpened:
    kind: str  # a pack key
    year: int | None
    opened: bool
    to_check: bool = False  # its date is still to check: the report puts it under no year


@dataclass(frozen=True)
class ScopeFacts:
    """What one focus version's review came to. `routes` are the searches it froze and `runs` what its sort recorded
    (none for a version sorted before searches were recorded). `checks` holds every version's spot check."""

    period: focus.FocusPeriod | None
    core: tuple[focus.CoreReason, ...]
    core_read: int
    entries: tuple[EntryOpened, ...]
    routes: tuple[focus.RouteKey, ...]
    runs: tuple[focus.RouteRun, ...]
    checks: tuple[focus.VersionSpotCheck, ...]
    current: int
    meaning_by_entry: bool = False  # the search by meaning compared each entry, not each whole page
    unsorted: int = 0  # entries the sort never reached: in no pile and not in the core
    unsorted_read: int = 0
    unlisted: tuple[int, ...] = ()  # page numbers whose entries the computer could not list, so no search saw them
    gone: Mapping[int, int] = field(default_factory=dict)  # by version: drawn entries that no longer exist
    aside: int = 0  # entries on pages set aside now: the numbers of a search are older, and may count some of them
    copies: int = 0  # entries on pages only suggested as copies: not set aside, so they are in `entries`
    core_copies: int = 0  # those of them that are in `core`


async def scope_facts(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    version: focus.FocusVersion,
    *,
    read: Collection[uuid.UUID],
    opened: Collection[uuid.UUID],
    pages: Collection[uuid.UUID],
    copies: Collection[uuid.UUID] = (),
) -> ScopeFacts:
    """`read` and `opened`: the pages the named expert read, and read or opened. `pages`: those not set aside.
    `copies`: those of `pages` suggested as copies (by the software or a person) and not confirmed."""
    settings = await focus.version_settings(conn, case_id, version.version)
    every = await entries_for_case(conn, case_id)
    entries = [e for e in every if e.page_id in pages]
    page = {e.id: e.page_id for e in entries}
    core = [c for c in await focus.core_entries(conn, case_id, version.version) if c.entry_id in page]
    unsorted = [i for i in await unsorted_entries(conn, case_id, version.version) if i in page]
    checks = await focus.spot_check_history(conn, case_id)
    doubtful = [e.id for e in entries if e.event_date is not None and e.date_basis == "please_check"]
    to_check = set(doubtful) - await checked_date_entries(conn, case_id, doubtful)  # the reader's own rule
    here = {e.id for e in every}  # with those on pages set aside: they are still in the records
    return ScopeFacts(
        period=settings.period if settings else None,
        core=tuple(c.reason for c in core),
        core_read=sum(1 for c in core if page[c.entry_id] in read),
        entries=tuple(
            EntryOpened(e.kind, e.event_date.year if e.event_date else None, e.page_id in opened, e.id in to_check)
            for e in entries
        ),
        routes=settings.routes if settings else (),
        runs=tuple(await focus.route_runs(conn, case_id, version.version)),
        checks=tuple(checks),
        current=version.version,
        meaning_by_entry=settings.meaning_by_entry if settings else False,
        unsorted=len(unsorted),
        unsorted_read=sum(1 for i in unsorted if page[i] in read),
        unlisted=tuple(await entries_unread_pages(conn, case_id)),
        gone={c.version: len(set(c.entry_ids) - here) for c in checks},
        aside=len(every) - len(entries),
        copies=sum(1 for e in entries if e.page_id in copies),
        core_copies=sum(1 for c in core if page[c.entry_id] in copies),
    )


async def unsorted_entries(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> set[uuid.UUID]:
    """The entries with no place in the sort of `version` (made after it, or not reached). Pages set aside are not
    left out here."""
    placed = {row.entry_id for row in (await focus.entry_bands(conn, case_id, version)).rows}
    return {e.id for e in await entries_for_case(conn, case_id)} - placed


async def current_spot_check(conn: AsyncConnection, case_id: uuid.UUID) -> focus.VersionSpotCheck | None:
    """The current version's spot check, with the size it was drawn under; None until it is drawn."""
    current = await focus.current_focus_version(conn, case_id)
    checks = await focus.spot_check_history(conn, case_id)
    return next((c for c in checks if current is not None and c.focus_version_id == current.id), None)


async def pile_in_sight(conn: AsyncConnection, case_id: uuid.UUID) -> set[uuid.UUID]:
    """The entries the spot check can draw from: not matched, not to read in full, on a page that is not set aside."""
    core = {c.entry_id for c in await focus.core_entries(conn, case_id)}
    rows = (await focus.entry_bands(conn, case_id)).rows
    return {row.entry_id for row in rows if row.band == "none" and row.entry_id not in core}


def fact_lines(facts: ScopeFacts, pack: MergedPack, unread: Sequence[str] = ()) -> list[str]:
    """The appendix's paragraphs for these facts, in order: earlier spot checks and what a sample does not show (they
    follow the current check's own line), entries to read in full, entries opened, searches, `unread` (what the
    software could not read reliably, `scope_unread.unread_lines`) and who set the order."""
    language = pack.language
    return [
        *_checks(facts, language),
        _core(facts, pack),
        *_not_sorted(facts, language),
        *_entries(facts, pack),
        *_searches(facts, language),
        *unread,
        word(language, "scope_order"),
        *([word(language, "scope_order_ai_read")] if _ai_read_ran(facts) else []),
    ]


def _ai_read_ran(facts: ScopeFacts) -> bool:
    return any(run.route == "ai_read" and run.status in ("ran", "partial") for run in facts.runs)


def gone_words(facts: ScopeFacts, version: int, language: str) -> str:
    """How many of the entries a version's spot check drew are no longer in the records (their pages were read again
    or removed). The expert did look at them, so the check still counts them."""
    gone = facts.gone.get(version, 0)
    return word(language, "scope_spot_gone", gone=counted(language, "entry", gone)) if gone else ""


def _checks(facts: ScopeFacts, language: str) -> list[str]:
    out = [
        word(
            language,
            "scope_earlier_check" if c.done else "scope_earlier_unfinished",
            version=c.version,
            drawn=counted(language, "entry", c.drawn),
            answered=c.relevant + c.not_relevant,
            relevant=c.relevant,
            not_relevant=c.not_relevant,
        )
        + gone_words(facts, c.version, language)
        for c in facts.checks
        if c.version != facts.current
    ]
    return [*out, word(language, "scope_sample_limit")] if any(c.drawn for c in facts.checks) else out


def _core(facts: ScopeFacts, pack: MergedPack) -> str:
    language = pack.language
    if facts.period is None:
        period = word(language, "scope_period_none")
    else:
        start, end = (long_date(language, pack.date_order, d) for d in (facts.period.start, facts.period.end))
        period = word(language, f"scope_period_{facts.period.source}", start=start, end=end)
    if not facts.runs:  # sorted before the list to read in full was worked out
        return f"{period} {word(language, 'scope_core_not_sorted')}"
    if not facts.core:
        return word(language, "scope_core_empty", period=period)
    reasons = Counter(facts.core)
    return word(
        language,
        "scope_core" if facts.period is not None else "scope_core_no_period",
        period=period,
        total=counted(language, "entry", len(facts.core)),
        in_period=reasons["period"],
        undated=reasons["undated"],
        kind=reasons["kind"],
        source=reasons["source"],
        read=facts.core_read,
    ) + _copies("scope_core_copies", facts.core_copies, language)


def _copies(key: str, count: int, language: str) -> str:
    """How many of a total are on pages only suggested as copies: the screens list those pages with the copies, while
    the report counts them until the expert confirms them. Empty when there are none."""
    return word(language, key, copies=counted(language, "entry", count)) if count else ""


def _not_sorted(facts: ScopeFacts, language: str) -> list[str]:
    """What no search could look at: entries the sort never reached, and pages whose entries could not be listed."""
    out = []
    if facts.unsorted:
        out.append(word(language, "scope_unsorted", total=facts.unsorted, read=facts.unsorted_read))
    if facts.unlisted:
        out.append(word(language, "scope_unlisted", pages=page_ranges(facts.unlisted)))
    return out


def _entries(facts: ScopeFacts, pack: MergedPack) -> list[str]:
    """Opened and not opened, by type (in the pack's order) and by year (entries with no date last)."""
    language = pack.language
    opened = sum(1 for e in facts.entries if e.opened)
    total = len(facts.entries)
    out = [
        word(
            language,
            "scope_entries",
            total=counted(language, "entry", total),
            opened=opened,
            unopened=total - opened,
        )
        + _copies("scope_entries_copies", facts.copies, language)
    ]
    if not facts.entries:
        return out
    found = {e.kind for e in facts.entries}
    known = [str(k["key"]) for k in pack.entry_kinds() if k["key"] in found]
    kinds = [*known, *sorted(found - set(known))]
    years = sorted({e.year for e in facts.entries if e.year is not None and not e.to_check})
    by_type = [(_plain(k), [e.opened for e in facts.entries if e.kind == k]) for k in kinds]
    by_year = [(str(y), [e.opened for e in facts.entries if e.year == y and not e.to_check]) for y in years]
    if unsure := [e.opened for e in facts.entries if e.to_check]:  # no year is stated for a date still to check
        by_year.append((word(language, "scope_date_to_check"), unsure))
    undated = [e.opened for e in facts.entries if e.year is None]
    if undated:
        by_year.append((word(language, "scope_no_date"), undated))
    out.append(word(language, "scope_by_type", groups=_groups(by_type, language)))
    out.append(word(language, "scope_by_year", groups=_groups(by_year, language)))
    return out


def _plain(key: str) -> str:
    """A pack key in plain words, as `section_label` does: the packs' own label for a kind is a screen's key."""
    return key.replace("_", " ")


def _groups(groups: Iterable[tuple[str, list[bool]]], language: str) -> str:
    return "; ".join(
        word(language, "scope_opened_group", name=name, opened=sum(seen), unopened=len(seen) - sum(seen))
        for name, seen in groups
    )


def _searches(facts: ScopeFacts, language: str) -> list[str]:
    """One line for every search there is, so one that failed, or was off, is as plain to see as one that ran."""
    if not facts.runs:
        return [word(language, "scope_runs_none")]
    runs = {run.route: run for run in facts.runs}
    out = []
    for route in focus.ROUTES:
        run = runs.get(route)
        if run is None:
            status = "missing" if route in facts.routes else "off"
        else:
            status = "nothing" if run.status == "off" and route in facts.routes else run.status
        name = f"scope_search_{route}"
        if route == "ai_read" and status in ("ran", "partial"):
            name = "scope_search_ai_read_ran"
        elif route == "meaning" and facts.meaning_by_entry:
            name = "scope_search_meaning_by_entry"
        said = f"scope_run_{status}"
        if facts.aside and status in ("ran", "partial", "failed"):
            said += "_aside"
        out.append(
            word(
                language,
                said,
                search=word(language, name),
                considered=counted(language, "entry", run.considered if run else 0),
                raised=run.raised if run else 0,
                missed=counted(language, "entry", run.not_covered if run else 0),
            )
        )
    return out
