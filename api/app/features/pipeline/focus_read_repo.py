"""SQL for the AI read of focused review (`focus_ai_reads`, migration 0156, decision 0048). Written by the
`read_focus_entries` job. Ids, keys and counts only, never a word of the page (rule 6).

Two of these jobs can run on a case at once: a sort queues one while an earlier one still asks. `claim` settles who asks
about an entry, and counts the try, before the model is called; `store_batch` ends the claim."""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row

from app.core.contracts.focus import READ_FOCUS, SCORE_FOCUS, RouteRun, RouteStatus
from app.core.contracts.set_aside import not_set_aside_sql
from app.features.pipeline import focus_raises_repo, focus_repo, page_versions, review_obligations
from app.features.pipeline.focus import ONE_RAISE, POSSIBLE, Scored
from app.features.pipeline.focus_read import RAISING, IssueRead, Read, raised
from app.features.pipeline.focus_repo import EntryRow

MOST_SORTS = 2  # sorts of a version that pay to ask about an entry the model gives no usable answer for
# Why a page the screening could not answer about is owed a read.
SCREENING_FAILED, CANNOT_ASSESS = "screening_failed", "screening_cannot_assess"

# The entries this search is for: sorted, readable, outside the "Must read in full" group and raised by no other search.
_ASKED_ABOUT = (
    " from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id join app.pages p on p.id = e.page_id"
    " left join app.focus_ai_reads a on a.entry_id = s.entry_id and a.focus_version_id = s.focus_version_id"
    " where s.case_id = %(case)s and s.focus_version_id = %(version)s and not p.quarantined"
    " and not s.core and s.band <> 'unreadable' and not exists (select 1 from app.entry_focus_raises r"
    " where r.entry_id = s.entry_id and r.focus_version_id = s.focus_version_id and r.route <> 'ai_read')"
)


def _open_to(row: str) -> str:
    """The job may ask about the entry of a row: a try is left, and no other job is asking about it now. A job that
    ran before had no answer (`not_read`), or died while it asked (`asking`, and it no longer runs)."""
    return (
        f"({row}.times_asked < %(most)s and (({row}.status = 'not_read' and {row}.job_id <> %(job)s)"
        f" or ({row}.status = 'asking' and ({row}.job_id = %(job)s or not exists (select 1 from app.jobs j"
        f" where j.id = {row}.job_id and j.status = 'running')))"
        f" or ({row}.status = 'stale' and {row}.job_id <> %(job)s)))"
    )


@dataclass(frozen=True)
class Claim:
    """The entries a run of a job asks about now. Two runs of one job (it stalled and was started again) share the job
    id, so a claim has an id of its own: the `batch_id` of its rows."""

    batch_id: uuid.UUID
    entry_ids: frozenset[uuid.UUID]


async def to_ask(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, job_id: uuid.UUID
) -> set[uuid.UUID]:
    """The entries still to ask about. One that was answered is never asked about again for the same version; one that
    was not is asked about again by the next job, but not by this one when it starts again, and not once `MOST_SORTS`
    jobs have asked: it stays without an answer, counted as not covered. An entry this job was asking about when it
    died is in the set even with no try left: `claim` refuses it, and it stays `asking`, so that a run which was only
    slow can still store its answer."""
    cur = await conn.execute(
        "select s.entry_id"
        + _ASKED_ABOUT
        + f" and (a.id is null or {_open_to('a')} or (a.status = 'asking' and a.job_id = %(job)s))",
        {"case": case_id, "version": focus_version_id, "job": job_id, "most": MOST_SORTS},
    )
    return {row[0] for row in await cur.fetchall()}


async def claim(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    rows: Sequence[EntryRow],
    *,
    prompt_version: str,
    job_id: uuid.UUID,
) -> Claim:
    """The entries of a batch this job may ask about now, each marked `asking` with its try counted. Commit it before
    the model is called: what happens after that, the try is used, unless `store_batch` gives it back. Claims on a
    version are made in turn, so each sees the ones before it."""
    batch_id = uuid.uuid4()
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai_read_claim:{focus_version_id}",))
    cur = await conn.execute(
        "insert into app.focus_ai_reads as held (entry_id, case_id, focus_version_id, status, times_asked,"
        " prompt_version, batch_id, job_id, page_id, text_version_id)"
        " select s.entry_id, s.case_id, s.focus_version_id, 'asking', 1, %(prompt)s, %(batch)s, %(job)s, e.page_id,"
        " (select v.id from app.page_text_versions v where v.page_id = e.page_id and v.case_id = s.case_id"
        " and v.superseded_at is null)"
        + _ASKED_ABOUT
        + " and exists (select 1 from jsonb_to_recordset(%(places)s::jsonb)"
        " as r(entry_id uuid, page_id uuid, first_n int, last_n int) where e.id = r.entry_id and e.page_id = r.page_id"
        " and e.first_n = r.first_n and e.last_n = r.last_n)"
        f" and (a.id is null or {_open_to('a')}) order by s.entry_id"
        " on conflict (entry_id, focus_version_id) do update set status = excluded.status,"
        " times_asked = held.times_asked + 1, prompt_version = excluded.prompt_version,"
        " batch_id = excluded.batch_id, job_id = excluded.job_id, page_id = excluded.page_id,"
        " text_version_id = excluded.text_version_id, grade = null, reason_key = null, word_ids = '{}',"
        " issue_results = '[]', assessed_word_ids = '{}', updated_at = now()"
        f" where {_open_to('held')} returning held.entry_id",
        {
            "case": case_id,
            "version": focus_version_id,
            "job": job_id,
            "most": MOST_SORTS,
            "prompt": prompt_version,
            "batch": batch_id,
            "places": json.dumps([_place(row) for row in rows]),
        },
    )
    return Claim(batch_id, frozenset(row[0] for row in await cur.fetchall()))


def _place(row: EntryRow) -> dict[str, Any]:
    """An entry and where its words were when they were read."""
    return {
        "entry_id": str(row.entry_id),
        "page_id": str(row.page_id),
        "first_n": row.first_n,
        "last_n": row.last_n,
    }


async def store_batch(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    rows: Sequence[EntryRow],
    reads: Mapping[uuid.UUID, Read],
    models: Mapping[uuid.UUID, str],
    *,
    batch_id: uuid.UUID,
    unused: Collection[uuid.UUID],
    prompt_version: str,
    job_id: uuid.UUID,
    issue_ids: Sequence[uuid.UUID] = (),
    requires_read: Collection[str] = (),
    failed: Collection[uuid.UUID] = (),
    partly: Mapping[uuid.UUID, Sequence[tuple[uuid.UUID, IssueRead]]] | None = None,
    run_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """One row for each entry of a batch, `not_read` for one with no usable answer, and a raise for each link found.
    An entry that has gone, or whose words changed since they were read, is skipped. An answer already stored is never
    replaced, nor is the row of an entry claimed under another `batch_id`. `unused`: the entries claimed for a request
    that cannot have reached the model, whose try is given back.

    `issue_ids`: the issues in the order asked, which the answers follow. For each entry stored, in this transaction: a
    grade the pack says needs a read (`requires_read`) owes its page one for that issue; an entry the model could not
    assess for an issue, never answered properly about (`failed`, which is asked about no more), or gave no answer for
    in its last try, owes its page one too. An obligation already there is not written again, and no later answer
    takes one away. `partly`: what was said, by issue, of an entry that has no answer about every issue. The entry has
    no grade and is asked about again, but a grade in it that needs a read owes one now.

    An entry whose page's words changed since it was claimed is stored `stale`: its answer is kept for the history, it
    raises nothing, owes nothing and its try is given back. Returns those entries, which are to be asked about
    again. The pages are locked first, so new words or a new picture come before all of this or after it."""
    await page_versions.lock_pages(conn, [row.page_id for row in rows])
    stale = await _stale(conn, case_id, focus_version_id, batch_id)
    for entry_id in sorted(stale):
        read = reads.get(entry_id)
        await conn.execute(
            "update app.focus_ai_reads set status = 'stale', grade = %s, reason_key = %s, word_ids = %s,"
            " model_id = %s, times_asked = greatest(times_asked - 1, 0), updated_at = now()"
            " where entry_id = %s and focus_version_id = %s and batch_id = %s",
            (
                read.grade if read else None,
                read.reason_key if read else None,
                list(read.word_ids) if read else [],
                models.get(entry_id),
                entry_id,
                focus_version_id,
                batch_id,
            ),
        )
    answers = [
        _place(row)
        | {
            "status": "read" if read is not None else "not_read",
            "grade": read.grade if read is not None else None,
            "reason_key": read.reason_key if read is not None else None,
            "word_ids": list(read.word_ids) if read is not None else [],
            "model_id": models[row.entry_id] if read is not None else None,
            "issue_results": _issue_results(read, issue_ids) if read is not None else [],
            "assessed_word_ids": list(read.assessed) if read is not None else [],
        }
        for row in rows
        if row.entry_id not in stale
        for read in (reads.get(row.entry_id),)
    ]
    cur = await conn.execute(
        "insert into app.focus_ai_reads as a (entry_id, case_id, focus_version_id, status, grade, reason_key, word_ids,"
        " model_id, prompt_version, batch_id, job_id, issue_results, assessed_word_ids)"
        " select e.id, %s, %s, r.status, r.grade, r.reason_key, r.word_ids, r.model_id, %s, %s, %s,"
        " r.issue_results, r.assessed_word_ids"
        " from jsonb_to_recordset(%s::jsonb) as r(entry_id uuid, page_id uuid, first_n int, last_n int, status text,"
        " grade text, reason_key text, word_ids text[], model_id text, issue_results jsonb, assessed_word_ids text[])"
        " join app.record_entries e on e.id = r.entry_id and e.page_id = r.page_id and e.first_n = r.first_n"
        " and e.last_n = r.last_n order by e.id for share of e"
        " on conflict (entry_id, focus_version_id) do update set status = excluded.status, grade = excluded.grade,"
        " reason_key = excluded.reason_key, word_ids = excluded.word_ids, model_id = excluded.model_id,"
        " times_asked = case when a.entry_id = any(%s) then greatest(a.times_asked, %s)"
        " else a.times_asked - (a.status = 'asking' and a.entry_id = any(%s))::int end,"
        " issue_results = excluded.issue_results, assessed_word_ids = excluded.assessed_word_ids,"
        " prompt_version = excluded.prompt_version, batch_id = excluded.batch_id, job_id = excluded.job_id,"
        " updated_at = now() where a.status = 'not_read' or (a.status = 'asking' and a.batch_id = excluded.batch_id)"
        " returning a.entry_id, a.status = 'not_read' and a.times_asked >= %s",
        (
            case_id,
            focus_version_id,
            prompt_version,
            batch_id,
            job_id,
            json.dumps(answers),
            list(failed),
            MOST_SORTS,
            list(unused),
            MOST_SORTS,
        ),
    )
    stored: dict[uuid.UUID, bool] = {entry_id: no_try_left for entry_id, no_try_left in await cur.fetchall()}
    for row in rows:
        if row.entry_id in stored:
            await _owe_for(
                conn,
                case_id,
                row,
                reads.get(row.entry_id),
                failed=stored[row.entry_id],
                partly=(partly or {}).get(row.entry_id, ()),
                issue_ids=issue_ids,
                requires_read=requires_read,
                run_id=run_id,
                job_id=job_id,
            )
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
    return stale


def _issue_results(read: Read, issue_ids: Sequence[uuid.UUID]) -> list[dict[str, Any]]:
    return [
        {"issue_id": str(issue_id), "grade": one.grade, "reason": one.reason_key, "supporting_word_ids": one.word_ids}
        for issue_id, one in zip(issue_ids, read.issues, strict=True)
    ]


async def _owe_for(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    row: EntryRow,
    read: Read | None,
    *,
    failed: bool,
    partly: Sequence[tuple[uuid.UUID, IssueRead]],
    issue_ids: Sequence[uuid.UUID],
    requires_read: Collection[str],
    run_id: uuid.UUID | None,
    job_id: uuid.UUID,
) -> None:
    """The obligations of one stored answer, or of the part of one there is."""
    found = list(zip(issue_ids, read.issues, strict=True)) if read is not None else list(partly)
    positives = [(issue_id, one) for issue_id, one in found if one.grade in RAISING and one.grade in requires_read]
    unsure = read is not None and any(one.grade == "cannot_assess" for one in read.issues)
    why = SCREENING_FAILED if failed else CANNOT_ASSESS if unsure else None
    if not positives and why is None:
        return
    source, text = await _versions(conn, case_id, row.page_id, job_id)
    if source is None:
        return
    for issue_id, one in positives:
        assert one.reason_key is not None
        await review_obligations.add(
            conn,
            case_id=case_id,
            page_id=row.page_id,
            source_version_id=source,
            origin=review_obligations.AI_POSITIVE,
            label_key=one.reason_key,
            issue_id=issue_id,
            run_id=run_id,
            entry_id=row.entry_id,
            entry_kind=row.kind,
            entry_first_n=row.first_n,
            entry_last_n=row.last_n,
            text_version_id=text,
        )
    if why is not None:
        await _owe_exception(conn, case_id, row, why, source, text, run_id=run_id)


async def owe_unread(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, job_id: uuid.UUID) -> None:
    """Each entry nobody will ask about again and that has no answer owes its page a read: one left `asking` in its
    last try by a job that no longer runs, or by this one (which has stored all it got), is never stored again."""
    cur = await conn.execute(
        "select s.entry_id"
        + _ASKED_ABOUT
        + " and a.times_asked >= %(most)s and (a.status = 'not_read' or (a.status = 'asking' and (a.job_id = %(job)s"
        " or not exists (select 1 from app.jobs j where j.id = a.job_id and j.status = 'running'))))",
        {"case": case_id, "version": focus_version_id, "job": job_id, "most": MOST_SORTS},
    )
    unread = {row[0] for row in await cur.fetchall()}
    if not unread:
        return
    rows = [row for row in await focus_repo.entries_to_score(conn, case_id) if row.entry_id in unread]
    await page_versions.lock_pages(conn, [row.page_id for row in rows])
    for row in rows:
        source, text = await _versions(conn, case_id, row.page_id, job_id)
        if source is not None:
            await _owe_exception(conn, case_id, row, SCREENING_FAILED, source, text)


async def _versions(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, job_id: uuid.UUID
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """The page's current picture and words, which an obligation is about."""
    source = await page_versions.ensure_source(conn, case_id, page_id, f"reconcile:{job_id}")
    text = await page_versions.current_text(conn, case_id, page_id)
    return source, text.id if text else None


async def _owe_exception(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    row: EntryRow,
    reason: str,
    source: uuid.UUID,
    text: uuid.UUID | None,
    *,
    run_id: uuid.UUID | None = None,
) -> None:
    if await review_obligations.known(conn, source, review_obligations.PROCESSING, row.entry_id):
        return
    await review_obligations.add(
        conn,
        case_id=case_id,
        page_id=row.page_id,
        source_version_id=source,
        origin=review_obligations.PROCESSING,
        label_key=reason,
        run_id=run_id,
        entry_id=row.entry_id,
        entry_kind=row.kind,
        entry_first_n=row.first_n,
        entry_last_n=row.last_n,
        text_version_id=text,
    )


async def core_graded(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> bool:
    """Whether every core entry of the version has its final grade, which for a core entry is the obligation to read
    its page (or a failure that owes one). False with no core entry: nothing was graded."""
    cur = await conn.execute(
        "select count(*), count(*) filter (where not exists (select 1 from app.page_review_obligations o"  # noqa: S608
        " where o.case_id = s.case_id and o.page_id = e.page_id and o.origin in ('core', 'processing_exception')"
        " and (o.entry_id = s.entry_id or o.entry_id is null)))"
        " from app.entry_focus_scores s join app.record_entries e on e.id = s.entry_id"
        " join app.pages p on p.id = e.page_id where s.case_id = %s and s.focus_version_id = %s and s.core"
        f" and not p.quarantined and {not_set_aside_sql('p')}",
        (case_id, focus_version_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0] and not row[1])


async def _stale(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, batch_id: uuid.UUID
) -> set[uuid.UUID]:
    """The claimed entries, locked, whose page's current words are not those claimed. A claim made before the page had
    a text version stays good while the only versions since were made from the words already stored."""
    cur = await conn.execute(
        "select a.entry_id, a.text_version_id, v.id, split_part(v.source_event, ':', 1) from app.focus_ai_reads a"
        " left join app.page_text_versions v on v.page_id = a.page_id and v.case_id = a.case_id"
        " and v.superseded_at is null where a.case_id = %s and a.focus_version_id = %s and a.batch_id = %s"
        " and a.status = 'asking' order by a.entry_id for update of a",
        (case_id, focus_version_id, batch_id),
    )
    return {
        entry_id
        for entry_id, claimed, latest, made_by in await cur.fetchall()
        if claimed != latest and not (claimed is None and made_by in ("backfill", "reconcile"))
    }


async def store_not_eligible(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    row: EntryRow,
    reason: str,
    *,
    prompt_version: str,
    job_id: uuid.UUID,
) -> None:
    """An entry the model cannot be asked about (`reason`: why), and with it, on the caller's transaction, the
    obligation for the expert to read its page. It takes the place of an earlier row without an answer."""
    source, text = await _versions(conn, case_id, row.page_id, job_id)
    await conn.execute(
        "insert into app.focus_ai_reads as a (entry_id, case_id, focus_version_id, status, not_eligible_reason,"
        " prompt_version, batch_id, job_id, page_id, text_version_id)"
        " values (%s, %s, %s, 'not_eligible', %s, %s, %s, %s, %s, %s) on conflict (entry_id, focus_version_id)"
        " do update set status = excluded.status, not_eligible_reason = excluded.not_eligible_reason,"
        " prompt_version = excluded.prompt_version, batch_id = excluded.batch_id, job_id = excluded.job_id,"
        " page_id = excluded.page_id, text_version_id = excluded.text_version_id, grade = null, reason_key = null,"
        " word_ids = '{}', model_id = null, updated_at = now() where a.status in ('not_read', 'stale')",
        (
            row.entry_id,
            case_id,
            focus_version_id,
            reason,
            prompt_version,
            uuid.uuid4(),
            job_id,
            row.page_id,
            text,
        ),
    )
    if source is not None:
        await _owe_exception(conn, case_id, row, reason, source, text)


async def passed_over(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    """Whether a sort started since this read was queued, and no read was queued since that sort: it had nothing to ask
    about but what this read held."""
    cur = await conn.execute(
        "select exists (select 1 from app.jobs me join app.jobs s on s.case_id = me.case_id where me.id = %(job)s"
        " and me.case_id = %(case)s and s.kind = %(sort)s and s.started_at > me.created_at and not exists"
        " (select 1 from app.jobs r where r.case_id = me.case_id and r.kind = %(read)s"
        " and r.created_at > s.started_at))",
        {"job": job_id, "case": case_id, "sort": SCORE_FOCUS, "read": READ_FOCUS},
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def release(conn: AsyncConnection, case_id: uuid.UUID, batch_ids: Collection[uuid.UUID]) -> None:
    """A run that failed is not asking any more. The tries stay used."""
    await conn.execute(
        "update app.focus_ai_reads set status = 'not_read', updated_at = now()"
        " where case_id = %s and status = 'asking' and batch_id = any(%s)",
        (case_id, list(batch_ids)),
    )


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
        f" count(*) filter (where a.status = 'read' and a.grade in ('clear', 'may') and {here}),"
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


Mark = Literal["sorted_at", "first_ai_answer_at", "screened_at", "core_graded_at"]


@dataclass(frozen=True)
class BatchCost:
    """What one batch cost (`focus_batch_usage`). None means not measured."""

    batch_id: uuid.UUID
    entries: int
    issues: int
    calls: int
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    estimated_input_tokens: int | None
    limiter_wait_ms: int
    rate_limited: int
    wall_ms: int


async def mark(conn: AsyncConnection, job_id: uuid.UUID, name: Mark, at: datetime | None = None) -> None:
    """Records a mark of a job, now unless `at` is given. A mark already recorded is not moved."""
    await conn.execute(
        sql.SQL(
            "insert into app.focus_job_marks as m (job_id, {c}) values (%s, coalesce(%s::timestamptz, now()))"
            " on conflict (job_id) do update set {c} = coalesce(m.{c}, excluded.{c})"
        ).format(c=sql.Identifier(name)),
        (job_id, at),
    )


async def store_usage(conn: AsyncConnection, job_id: uuid.UUID, cost: BatchCost) -> None:
    await conn.execute(
        "insert into app.focus_batch_usage (job_id, batch_id, entries, issues, calls, input_tokens, output_tokens,"
        " thinking_tokens, estimated_input_tokens, limiter_wait_ms, rate_limited, wall_ms)"
        " values (%(job_id)s, %(batch_id)s, %(entries)s, %(issues)s, %(calls)s, %(input_tokens)s, %(output_tokens)s,"
        " %(thinking_tokens)s, %(estimated_input_tokens)s, %(limiter_wait_ms)s, %(rate_limited)s, %(wall_ms)s)",
        asdict(cost) | {"job_id": job_id},
    )


async def answered(conn: AsyncConnection, case_id: uuid.UUID, batch_id: uuid.UUID) -> bool:
    """Whether an answer of this batch was stored: one whose entry changed while it was asked about is not."""
    cur = await conn.execute(
        "select exists (select 1 from app.focus_ai_reads where case_id = %s and batch_id = %s and status = 'read')",
        (case_id, batch_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def left_to_screen(
    conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID, job_id: uuid.UUID
) -> set[uuid.UUID] | None:
    """The entries this search is for that have no answer and no try used: screened only if they have no words. None
    when an entry is certainly not screened: not reached, with a try left, or being asked about by another job that
    runs. One left as `asking` by a run that ended, this job's own earlier run included, is out of tries."""
    cur = await conn.execute(
        "select s.entry_id, a.id is null or a.times_asked > 0"
        + _ASKED_ABOUT
        + " and (a.id is null or (a.status not in ('read', 'not_eligible') and (a.times_asked < %(most)s"
        " or (a.status = 'asking'"
        " and a.job_id <> %(job)s and exists (select 1 from app.jobs j where j.id = a.job_id"
        " and j.status = 'running')))))",
        {"case": case_id, "version": focus_version_id, "job": job_id, "most": MOST_SORTS},
    )
    rows = await cur.fetchall()
    return None if any(open_ for _, open_ in rows) else {entry_id for entry_id, _ in rows}


async def measurements(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The marks of each read job of a case, and its batch rows, oldest first. Each row's `job` numbers its job."""
    async with conn.cursor(row_factory=dict_row) as cur:
        jobs = (
            " from (select id, row_number() over (order by created_at, id) as job from app.jobs"
            " where case_id = %s and kind = %s) j"
        )
        await cur.execute(
            "select j.job, m.sorted_at, m.first_ai_answer_at, m.screened_at, m.core_graded_at"
            + jobs
            + " join app.focus_job_marks m on m.job_id = j.id order by j.job",
            (case_id, READ_FOCUS),
        )
        marks = await cur.fetchall()
        await cur.execute(
            "select j.job, u.entries, u.issues, u.calls, u.input_tokens, u.output_tokens, u.thinking_tokens,"
            " u.estimated_input_tokens, u.limiter_wait_ms, u.rate_limited, u.wall_ms"
            + jobs
            + " join app.focus_batch_usage u on u.job_id = j.id order by j.job, u.at, u.id",
            (case_id, READ_FOCUS),
        )
        batches = await cur.fetchall()
    return marks, batches
