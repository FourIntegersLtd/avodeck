"""SQL for what each search of a focused review raised and how it went (`entry_focus_raises` and `focus_route_runs`,
migration 0154, decision 0048). Written by the `score_focus` and `read_focus_entries` jobs; read by the other slices
through `core/contracts/focus.py`. Ids, keys and counts only (rule 6).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping, Sequence

from psycopg import AsyncConnection

from app.core.contracts.focus import RouteKey, RouteRun
from app.features.pipeline.focus import Scored


async def add_raises(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    route: RouteKey,
    scored: Sequence[Scored],
    covered: Collection[uuid.UUID],
    *,
    model_id: str | None = None,
    prompt_version: str | None = None,
) -> None:
    """Adds what `route` raised for the entries it looked at (`covered`). What it raised in an earlier sort of the
    version stays: the only raises ever removed are those whose words left the entry, and the database does that
    (migration 0157). An entry that no longer exists is skipped."""
    if not covered:
        return
    rows = [
        {
            "entry_id": str(each.entry_id),
            "reason_key": found.reason_key,
            "mention": found.mention,
            "term_id": str(found.term_id) if found.term_id is not None else None,
            "word_ids": list(found.word_ids),
        }
        for each in scored
        if each.entry_id in covered
        for found in each.raises
        if found.route == route
    ]
    await conn.execute(
        "insert into app.entry_focus_raises"
        " (entry_id, case_id, focus_version_id, route, reason_key, mention, term_id, word_ids, model_id,"
        " prompt_version)"
        " select r.entry_id, %s, %s, %s, r.reason_key, r.mention, r.term_id, r.word_ids, %s, %s"
        " from jsonb_to_recordset(%s::jsonb)"
        " as r(entry_id uuid, reason_key text, mention text, term_id uuid, word_ids text[])"
        " join app.record_entries e on e.id = r.entry_id"
        " on conflict do nothing",
        (case_id, focus_version_id, route, model_id, prompt_version, json.dumps(rows)),
    )


async def raised_entries(conn: AsyncConnection, focus_version_id: uuid.UUID) -> dict[RouteKey, set[uuid.UUID]]:
    """The entries each search raised in this version, in this sort or an earlier one."""
    cur = await conn.execute(
        "select route, array_agg(distinct entry_id) from app.entry_focus_raises where focus_version_id = %s"
        " group by route",
        (focus_version_id,),
    )
    return {route: set(entry_ids) for route, entry_ids in await cur.fetchall()}


async def lock_run(conn: AsyncConnection, focus_version_id: uuid.UUID, route: RouteKey) -> None:
    """Holds a route's run record until the transaction ends, so that two that bring it up to date count in turn."""
    await conn.execute(
        "select 1 from app.focus_route_runs where focus_version_id = %s and route = %s for update",
        (focus_version_id, route),
    )


async def missed_entries(conn: AsyncConnection, focus_version_id: uuid.UUID) -> dict[str, set[uuid.UUID]]:
    """The entries each search of the version could not look at, for the searches whose record names them (0158)."""
    cur = await conn.execute(
        "select route, missed_entry_ids from app.focus_route_runs"
        " where focus_version_id = %s and missed_entry_ids is not null",
        (focus_version_id,),
    )
    return {route: set(ids) for route, ids in await cur.fetchall()}


async def store_runs(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    runs: Sequence[RouteRun],
    *,
    pack_versions: Mapping[str, str],
    rule_set: int,
    missed: Mapping[str, Collection[uuid.UUID] | None] | None = None,
) -> None:
    """One record per route for this version; a second sort replaces it, so it always speaks of the newest.
    `missed`: the entries each search could not look at; none or no key when they are not known."""
    for run in runs:
        await conn.execute(
            "insert into app.focus_route_runs (case_id, focus_version_id, route, status, considered, raised,"
            " not_covered, missed_entry_ids, pack_versions, rule_set, started_at, finished_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)"
            " on conflict (focus_version_id, route) do update set status = excluded.status,"
            " considered = excluded.considered, raised = excluded.raised, not_covered = excluded.not_covered,"
            " missed_entry_ids = excluded.missed_entry_ids, pack_versions = excluded.pack_versions,"
            " rule_set = excluded.rule_set,"
            " started_at = excluded.started_at, finished_at = excluded.finished_at",
            (
                case_id,
                focus_version_id,
                run.route,
                run.status,
                run.considered,
                run.raised,
                run.not_covered,
                None if (ids := (missed or {}).get(run.route)) is None else sorted(ids),
                json.dumps(dict(pack_versions)),
                rule_set,
                run.started_at,
                run.finished_at,
            ),
        )
