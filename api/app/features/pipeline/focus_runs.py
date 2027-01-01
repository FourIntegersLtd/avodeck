"""Which run of the AI read of focused review said what (`focus_runs` and its events and results, migration 0184).

A run is one immutable statement of what was asked and with what. A job continues the unfinished run of its case with
the same configuration, unless it asks again about an entry that run already holds an answer for, or about a page whose
words have changed since that run had an answer there: that is a new run, and a new answer about the same entry points
back at the old one. Events and results are only ever added, and a run's
status is computed from them. Ids, state codes and counts only, never a word, a word id or a fingerprint (rule 6)."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

Status = Literal["running", "finished", "finished_with_unread", "abandoned"]
_LIVE_JOBS = ("queued", "running", "paused")

# Run `r` has an answer about one of the entries, or about words their pages no longer have. Extracting a page again
# gives its entries new ids, so the entry alone does not tell.
_ANSWERED = (
    "exists (select 1 from app.focus_run_results a where a.run_id = r.id and (a.entry_id = any(%(entries)s) or exists"
    " (select 1 from app.page_text_versions v join app.record_entries e on e.page_id = v.page_id"
    " where v.id = a.text_version_id and v.superseded_at is not null and e.id = any(%(entries)s))))"
)


@dataclass(frozen=True)
class RunConfig:
    """What a run asks with. Any change is a new run. The identifier stripping has no version of its own: it changes
    with the code (`code_version`) and the packs."""

    focus_version_id: uuid.UUID
    model_id: str
    prompt_version: str
    prompt_hash: str
    pack_versions: Mapping[str, str]
    max_output_tokens: int
    batch_settings: Mapping[str, int]
    code_version: str | None


@dataclass(frozen=True)
class Event:
    kind: str
    job_id: uuid.UUID
    entry_id: uuid.UUID | None = None
    state: str | None = None


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def prompt_hash(system: str, schema: Mapping[str, Any]) -> str:
    return _sha([system, schema])


def config_hash(config: RunConfig) -> str:
    return _sha(asdict(config))


def status_of(events: Sequence[Event], live_jobs: Collection[uuid.UUID]) -> Status:
    """`events` oldest first; `live_jobs`: the jobs that may still go on."""
    if any(e.kind == "run_finished" for e in events):
        last = {e.entry_id: e.state for e in events if e.kind == "entry_state"}
        return "finished" if all(state == "read" for state in last.values()) else "finished_with_unread"
    return "running" if any(e.job_id in live_jobs for e in events) else "abandoned"


def code_version() -> str | None:
    """The release that asks. A job's own `code_version` is the release that queued it."""
    return os.environ.get("CODE_VERSION") or None


async def _lock(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """Opening and ending a case's runs happen in turn, so each sees the ones before it."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"focus_run:{case_id}",))


async def _event(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    kind: str,
    job_id: uuid.UUID,
    *,
    batch_id: uuid.UUID | None = None,
    entries: int | None = None,
) -> None:
    await conn.execute(
        "insert into app.focus_run_events (case_id, run_id, kind, job_id, batch_id, entries)"
        " values (%s, %s, %s, %s, %s, %s)",
        (case_id, run_id, kind, job_id, batch_id, entries),
    )


async def _states(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    job_id: uuid.UUID,
    entry_ids: Collection[uuid.UUID],
    state: str,
    batch_id: uuid.UUID | None = None,
) -> None:
    await conn.execute(
        "insert into app.focus_run_events (case_id, run_id, kind, job_id, batch_id, entry_id, state)"
        " select %s, %s, 'entry_state', %s, %s, e, %s from unnest(%s::uuid[]) as e",
        (case_id, run_id, job_id, batch_id, state, sorted(entry_ids)),
    )


async def open_run(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    config: RunConfig,
    *,
    job_id: uuid.UUID,
    waiting: Collection[uuid.UUID],
) -> uuid.UUID:
    """The run a job writes to, about the entries it is `waiting` to ask about."""
    await _lock(conn, case_id)
    wanted = config_hash(config)
    cur = await conn.execute(
        "select r.id from app.focus_runs r where r.case_id = %(case)s and r.config_hash = %(hash)s"
        " and not exists (select 1 from app.focus_run_events e where e.run_id = r.id and e.kind = 'run_finished')"
        f" and not {_ANSWERED} order by r.started_at desc limit 1",
        {"case": case_id, "hash": wanted, "entries": list(waiting)},
    )
    row = await cur.fetchone()
    if row is None:
        cur = await conn.execute(
            "insert into app.focus_runs (case_id, focus_version_id, model_id, prompt_version, prompt_hash,"
            " pack_versions, max_output_tokens, batch_settings, code_version, config_hash)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
            (
                case_id,
                config.focus_version_id,
                config.model_id,
                config.prompt_version,
                config.prompt_hash,
                Jsonb(dict(config.pack_versions)),
                config.max_output_tokens,
                Jsonb(dict(config.batch_settings)),
                config.code_version,
                wanted,
            ),
        )
        row = await cur.fetchone()
        assert row is not None
    run_id: uuid.UUID = row[0]
    await _event(conn, case_id, run_id, "job_joined", job_id, entries=len(waiting))
    cur = await conn.execute(
        "select distinct entry_id from app.focus_run_events where run_id = %s and entry_id is not null", (run_id,)
    )
    known = {r[0] for r in await cur.fetchall()}
    await _states(conn, case_id, run_id, job_id, set(waiting) - known, "waiting")
    return run_id


async def run_for_batch(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    config: RunConfig,
    run_id: uuid.UUID,
    *,
    job_id: uuid.UUID,
    claimed: Collection[uuid.UUID],
) -> uuid.UUID:
    """The run a batch belongs to: the job's, unless another job of it got an answer about one of the entries since
    this one opened it. Called once the entries are claimed, so no other job can answer about them any more."""
    cur = await conn.execute(
        f"select 1 from app.focus_runs r where r.id = %(run)s and {_ANSWERED}",
        {"run": run_id, "entries": list(claimed)},
    )
    if await cur.fetchone() is None:
        return run_id
    return await open_run(conn, case_id, config, job_id=job_id, waiting=claimed)


async def dispatched(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    job_id: uuid.UUID,
    batch_id: uuid.UUID,
    entry_ids: Collection[uuid.UUID],
) -> None:
    await _event(conn, case_id, run_id, "batch_dispatched", job_id, batch_id=batch_id, entries=len(entry_ids))
    await _states(conn, case_id, run_id, job_id, entry_ids, "asking", batch_id)


async def answered(
    conn: AsyncConnection, case_id: uuid.UUID, run_id: uuid.UUID, job_id: uuid.UUID, batch_id: uuid.UUID, count: int
) -> None:
    await _event(conn, case_id, run_id, "batch_answered", job_id, batch_id=batch_id, entries=count)


async def record(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    job_id: uuid.UUID,
    entry_ids: Collection[uuid.UUID],
    batch_id: uuid.UUID | None = None,
) -> None:
    """The stored answer of each of these entries that this job asked about in the batch, or (no batch) found it could
    not ask about, as a result of the run. An entry still `asking`, or stored by another job or batch, is left. Called
    in the transaction that stored the answer."""
    cur = await conn.execute(
        "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, text_version_id, batch_id, status,"
        " grade, reason_key, word_ids, model_id, issue_results, assessed_word_ids, supersedes_id)"
        " select a.case_id, %(run)s, a.entry_id, a.page_id, a.text_version_id, a.batch_id, a.status, a.grade,"
        " a.reason_key, a.word_ids, a.model_id, a.issue_results, a.assessed_word_ids,"
        " (select p.id from app.focus_run_results p where p.case_id = a.case_id"
        " and p.entry_id = a.entry_id order by p.seq desc limit 1)"
        " from app.focus_ai_reads a where a.case_id = %(case)s and a.entry_id = any(%(entries)s)"
        " and a.job_id = %(job)s and (%(batch)s::uuid is null or a.batch_id = %(batch)s)"
        " and a.status <> 'asking' and a.page_id is not null"
        " and a.focus_version_id = (select focus_version_id from app.focus_runs where id = %(run)s)"
        " on conflict (run_id, batch_id, entry_id) do nothing returning entry_id, status, batch_id",
        {"case": case_id, "run": run_id, "job": job_id, "batch": batch_id, "entries": list(entry_ids)},
    )
    for entry_id, state, batch_id in await cur.fetchall():
        await _states(conn, case_id, run_id, job_id, [entry_id], state, batch_id)


async def released(
    conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID, batch_ids: Collection[uuid.UUID]
) -> None:
    """A run of the job failed: the entries of its claims that were let go are not being asked about."""
    await conn.execute(
        "insert into app.focus_run_events (case_id, run_id, kind, job_id, batch_id, entry_id, state)"
        " select e.case_id, e.run_id, 'entry_state', e.job_id, e.batch_id, e.entry_id, a.status"
        " from app.focus_run_events e join app.focus_ai_reads a on a.entry_id = e.entry_id and a.batch_id = e.batch_id"
        " where e.case_id = %s and e.job_id = %s and e.batch_id = any(%s) and e.state = 'asking'"
        " and a.status <> 'asking' and not exists (select 1 from app.focus_run_events l where l.run_id = e.run_id"
        " and l.entry_id = e.entry_id and l.seq > e.seq)",
        (case_id, job_id, list(batch_ids)),
    )


async def end(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID) -> None:
    """The job is done with its runs. The last job of a run that may still go on finishes it."""
    await _lock(conn, case_id)
    cur = await conn.execute(
        "select distinct e.run_id from app.focus_run_events e where e.case_id = %s and e.job_id = %s"
        " and not exists (select 1 from app.focus_run_events f where f.run_id = e.run_id and f.kind = 'run_finished')",
        (case_id, job_id),
    )
    for (run_id,) in await cur.fetchall():
        others = await conn.execute(
            "select exists (select 1 from app.focus_run_events e join app.jobs j on j.id = e.job_id"
            " where e.run_id = %(run)s and e.job_id <> %(job)s and j.status = any(%(live)s) and not exists"
            " (select 1 from app.focus_run_events l where l.run_id = e.run_id and l.job_id = e.job_id"
            " and l.kind = 'job_left'))",
            {"run": run_id, "job": job_id, "live": list(_LIVE_JOBS)},
        )
        busy = await others.fetchone()
        await _event(conn, case_id, run_id, "job_left" if busy and busy[0] else "run_finished", job_id)


async def status(conn: AsyncConnection, case_id: uuid.UUID, run_id: uuid.UUID) -> Status:
    cur = await conn.execute(
        "select kind, job_id, entry_id, state from app.focus_run_events where case_id = %s and run_id = %s"
        " order by seq",
        (case_id, run_id),
    )
    events = [Event(*row) for row in await cur.fetchall()]
    cur = await conn.execute(
        "select id from app.jobs where case_id = %s and id = any(%s) and status = any(%s)",
        (case_id, list({e.job_id for e in events}), list(_LIVE_JOBS)),
    )
    return status_of(events, {row[0] for row in await cur.fetchall()})
