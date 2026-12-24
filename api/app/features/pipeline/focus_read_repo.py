"""SQL for the AI read of focused review (`focus_ai_reads`, migration 0156, decision 0048). Written by the
`read_focus_entries` job. Ids, keys and counts only, never a word of the page (rule 6)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime

from psycopg import AsyncConnection

from app.core.contracts.focus import RouteRun, RouteStatus
from app.core.contracts.set_aside import not_set_aside_sql
from app.features.pipeline import focus_raises_repo
from app.features.pipeline.focus import ONE_RAISE, POSSIBLE, Scored
from app.features.pipeline.focus_read import Read, raised
from app.features.pipeline.focus_repo import EntryRow

MOST_SORTS = 2  # sorts of a version that pay to ask about an entry the model gives no usable answer for

# The entries this search is for: sorted, readable, outside the "Must read in full" group and raised by no other search.
_ASKED_ABOUT = (
    " from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id join app.pages p on p.id = e.page_id"
    " left join app.focus_ai_reads a on a.entry_id = s.entry_id and a.focus_version_id = s.focus_version_id"
    " where s.case_id = %(case)s and s.focus_version_id = %(version)s and not p.quarantined"
    " and not s.core and s.band <> 'unreadable' and not exists (select 1 from app.entry_focus_raises r"
    " where r.entry_id = s.entry_id and r.focus_version_id = s.focus_version_id and r.route <> 'ai_read')"
)


async def to_ask(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, job_id: uuid.UUID
) -> set[uuid.UUID]:
    """The entries still to ask about. One that was answered is never asked about again for the same version; one that
    was not is asked about again by the next job, but not by this one when it starts again, and not once `MOST_SORTS`
    jobs have asked: it stays without an answer, counted as not covered."""
    cur = await conn.execute(
        "select s.entry_id" + _ASKED_ABOUT + " and (a.id is null or (a.status = 'not_read'"
        " and a.job_id <> %(job)s and a.times_asked < %(most)s))",
        {"case": case_id, "version": focus_version_id, "job": job_id, "most": MOST_SORTS},
    )
    return {row[0] for row in await cur.fetchall()}


async def store_batch(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    rows: Sequence[EntryRow],
    reads: Mapping[uuid.UUID, Read],
    models: Mapping[uuid.UUID, str],
    *,
    asked: Collection[uuid.UUID],
    prompt_version: str,
    job_id: uuid.UUID,
) -> None:
    """One row for each entry of a batch, `not_read` for one with no usable answer, and a raise for each link found.
    An entry that has gone, or whose words changed since they were read, is skipped, and an answer already stored is
    never replaced. `asked`: the entries the model was asked about, counted in `times_asked`."""
    answers = [
        {
            "entry_id": str(row.entry_id),
            "page_id": str(row.page_id),
            "first_n": row.first_n,
            "last_n": row.last_n,
            "status": "read" if read is not None else "not_read",
            "grade": read.grade if read is not None else None,
            "reason_key": read.reason_key if read is not None else None,
            "word_ids": list(read.word_ids) if read is not None else [],
            "model_id": models[row.entry_id] if read is not None else None,
            "times_asked": int(row.entry_id in asked),
        }
        for row in rows
        for read in (reads.get(row.entry_id),)
    ]
    cur = await conn.execute(
        "insert into app.focus_ai_reads as a (entry_id, case_id, focus_version_id, status, grade, reason_key, word_ids,"
        " model_id, times_asked, prompt_version, batch_id, job_id)"
        " select e.id, %s, %s, r.status, r.grade, r.reason_key, r.word_ids, r.model_id, r.times_asked, %s, %s, %s"
        " from jsonb_to_recordset(%s::jsonb) as r(entry_id uuid, page_id uuid, first_n int, last_n int, status text,"
        " grade text, reason_key text, word_ids text[], model_id text, times_asked int)"
        " join app.record_entries e on e.id = r.entry_id and e.page_id = r.page_id and e.first_n = r.first_n"
        " and e.last_n = r.last_n for share of e"
        " on conflict (entry_id, focus_version_id) do update set status = excluded.status, grade = excluded.grade,"
        " reason_key = excluded.reason_key, word_ids = excluded.word_ids, model_id = excluded.model_id,"
        " times_asked = a.times_asked + excluded.times_asked,"
        " prompt_version = excluded.prompt_version, batch_id = excluded.batch_id, job_id = excluded.job_id,"
        " updated_at = now() where a.status = 'not_read' returning a.entry_id",
        (case_id, focus_version_id, prompt_version, uuid.uuid4(), job_id, json.dumps(answers)),
    )
    stored = {row[0] for row in await cur.fetchall()}
    links = [
        (entry_id, models[entry_id], found)
        for entry_id, read in reads.items()
        if entry_id in stored and (found := raised(read)) is not None
    ]
    for model_id in sorted({model for _, model, _ in links}):
        by_model = {entry_id: found for entry_id, model, found in links if model == model_id}
        await focus_raises_repo.add_raises(
            conn,
            case_id,
            focus_version_id,
            "ai_read",
            [Scored(entry_id, POSSIBLE, ONE_RAISE, (), raises=(found,)) for entry_id, found in by_model.items()],
            by_model.keys(),
            model_id=model_id,
            prompt_version=prompt_version,
        )
    await lift(conn, case_id, focus_version_id)


async def lift(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> None:
    """Moves each entry the AI read raised up to `possible` when no other search put it anywhere. It only ever moves
    an entry up, so a sort that stored its piles at the same moment cannot leave one below its raise."""
    await conn.execute(
        "update app.entry_focus_scores s set band = %s, score = %s"
        " where s.case_id = %s and s.focus_version_id = %s and s.band = 'none' and exists ("
        " select 1 from app.entry_focus_raises r where r.entry_id = s.entry_id"
        " and r.focus_version_id = s.focus_version_id and r.route = 'ai_read')",
        (POSSIBLE, ONE_RAISE, case_id, focus_version_id),
    )


async def run_of(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    started_at: datetime,
    *,
    asked: bool,
) -> RouteRun:
    """How the search went, counted from what is stored without the pages set aside. An entry with no answer on such a
    page is still asked about, and counted when its page is back and sorted again. `asked` False (the flag is off, or
    there is no issue to ask about) is `off`, unless answers were stored before."""
    here = not_set_aside_sql("p")
    cur = await conn.execute(
        f"select count(*) filter (where a.status = 'read' and {here}),"
        f" count(*) filter (where a.grade in ('clear', 'may') and {here}),"
        " count(*) filter (where a.status = 'read'),"
        f" count(*) filter (where a.status is distinct from 'read' and {here})" + _ASKED_ABOUT,
        {"case": case_id, "version": focus_version_id},
    )
    row = await cur.fetchone()
    assert row is not None
    considered, links, answered, missed = row
    status: RouteStatus = "ran" if not missed else "partial" if considered else "failed"
    if not asked and not answered:
        status, missed = "off", 0
    return RouteRun(
        route="ai_read",
        status=status,
        considered=considered,
        raised=links,
        not_covered=missed,
        started_at=started_at,
        finished_at=datetime.now(UTC),
    )
