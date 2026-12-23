"""The facts of a focused review that the "What I reviewed" appendix states (decision 0048): the must-read core, the
entries opened and not opened, how each search went, the spot checks of earlier versions and what a sample does not
show.

Counts, dates and pack keys only. Nothing here is a percentage or says how well the searches work, and AI is named
only when a search that uses it ran. The words are `words.py`'s, in the pack's language.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.core.contracts import focus
from app.core.contracts.record_entries import entries_for_case
from app.core.packs import MergedPack
from app.features.report.words import counted, long_date, word


@dataclass(frozen=True)
class EntryOpened:
    kind: str  # a pack key
    year: int | None
    opened: bool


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


async def scope_facts(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    version: focus.FocusVersion,
    *,
    read: Collection[uuid.UUID],
    opened: Collection[uuid.UUID],
    pages: Collection[uuid.UUID],
) -> ScopeFacts:
    """`read` and `opened`: the pages the named expert read, and read or opened. `pages`: those not set aside."""
    settings = await focus.version_settings(conn, case_id, version.version)
    entries = [e for e in await entries_for_case(conn, case_id) if e.page_id in pages]
    page = {e.id: e.page_id for e in entries}
    core = [c for c in await focus.core_entries(conn, case_id, version.version) if c.entry_id in page]
    return ScopeFacts(
        period=settings.period if settings else None,
        core=tuple(c.reason for c in core),
        core_read=sum(1 for c in core if page[c.entry_id] in read),
        entries=tuple(
            EntryOpened(e.kind, e.event_date.year if e.event_date else None, e.page_id in opened) for e in entries
        ),
        routes=settings.routes if settings else (),
        runs=tuple(await focus.route_runs(conn, case_id, version.version)),
        checks=tuple(await focus.spot_check_history(conn, case_id)),
        current=version.version,
    )


async def current_spot_check(conn: AsyncConnection, case_id: uuid.UUID) -> focus.VersionSpotCheck | None:
    """The current version's spot check, with the size it was drawn under; None until it is drawn."""
    current = await focus.current_focus_version(conn, case_id)
    checks = await focus.spot_check_history(conn, case_id)
    return next((c for c in checks if current is not None and c.focus_version_id == current.id), None)


async def pile_in_sight(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """How many entries the spot check can draw from: not matched, not must-read, on a page that is not set aside."""
    core = {c.entry_id for c in await focus.core_entries(conn, case_id)}
    rows = (await focus.entry_bands(conn, case_id)).rows
    return sum(1 for row in rows if row.band == "none" and row.entry_id not in core)


def fact_lines(facts: ScopeFacts, pack: MergedPack) -> list[str]:
    """The appendix's paragraphs for these facts, in order: earlier spot checks and what a sample does not show (they
    follow the current check's own line), must-read entries, entries opened, searches, and who set the order."""
    language = pack.language
    return [
        *_checks(facts, language),
        _core(facts, pack),
        *_entries(facts, pack),
        *_searches(facts, language),
        word(language, "scope_order"),
    ]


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
    if not facts.runs:  # sorted before the must-read core was worked out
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
    )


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
    ]
    if not facts.entries:
        return out
    found = {e.kind for e in facts.entries}
    known = [str(k["key"]) for k in pack.entry_kinds() if k["key"] in found]
    kinds = [*known, *sorted(found - set(known))]
    years = sorted({e.year for e in facts.entries if e.year is not None})
    by_type = [(_plain(k), [e.opened for e in facts.entries if e.kind == k]) for k in kinds]
    by_year = [(str(y), [e.opened for e in facts.entries if e.year == y]) for y in years]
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
            status = run.status
        used_ai = route == "ai_read" and status in ("ran", "partial")
        out.append(
            word(
                language,
                f"scope_run_{status}",
                search=word(language, "scope_search_ai_read_ran" if used_ai else f"scope_search_{route}"),
                considered=counted(language, "entry", run.considered if run else 0),
                raised=run.raised if run else 0,
                missed=counted(language, "entry", run.not_covered if run else 0),
            )
        )
    return out
