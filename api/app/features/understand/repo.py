"""SQL for slice D: the facts a person may see, and the latest availability override of each.

Checked facts (verified, edited) show everywhere; suggestions only on pages the person has read
(rule 3, through slice B's read log; with no log nothing unchecked shows); rejected facts never.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import Request
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.core.contracts.fact_flags import RECHECK
from app.core.contracts.fact_values import open_rows, value_columns
from app.core.contracts.reading import PageReadLog
from app.features.understand import arrival, services
from app.features.understand.common import case_pack

CHECKED = ("verified", "edited")


@dataclass(frozen=True)
class SeenFact:
    fact_id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    kind: str
    fields: dict[str, Any]
    value: str | None
    event_date: date | None
    available_at: date | None
    status: str
    version: int
    source: str | None = None
    bbox: Any = None
    date_basis: str | None = None
    first_word_n: int | None = None
    stored_basis: str | None = None
    override: str | None = None
    needs_recheck: bool = False
    """The reader's "Please check" flag: a checked fact whose page was read again is not checked until it is again."""


def date_to_check(fact: SeenFact) -> bool:
    """A suggestion whose date the software was not sure of. Once the expert has checked the entry the note goes."""
    return fact.status == "suggested" and fact.date_basis == "please_check"


def is_checked(fact: SeenFact) -> bool:
    """Checked as the reader shows it: `verified` or `edited`, and not flagged "Please check"."""
    return fact.status in CHECKED and not fact.needs_recheck


async def person_id(conn: AsyncConnection) -> uuid.UUID:
    row = await (await conn.execute("select app.current_person_id()")).fetchone()
    assert row is not None and row[0] is not None
    return uuid.UUID(str(row[0]))


Arrivals = tuple[list[uuid.UUID], list[date | None], list[str | None]]
"""Fact ids with the day and basis worked out for each, in step, to pass to `_BASE`."""


async def arrivals(request: Request, conn: AsyncConnection, case_id: uuid.UUID) -> Arrivals:
    """Worked out once per request, for the facts nothing has stored an arrival for yet."""
    cached: dict[uuid.UUID, Arrivals] = getattr(request.state, "arrivals", {})
    if case_id not in cached:
        pack = await case_pack(request, conn, case_id)
        worked = (await arrival.work_out(conn, case_id, pack)).worked
        cached[case_id] = (
            list(worked),
            [a.available_at for a in worked.values()],
            [a.basis for a in worked.values()],
        )
        request.state.arrivals = cached
    return cached[case_id]


async def read_pages(request: Request, conn: AsyncConnection, case_id: uuid.UUID) -> set[uuid.UUID]:
    """The pages whose suggestions this person may see (rule 3): read for citing, and read in their present picture."""
    log: PageReadLog | None = getattr(request.app.state, "page_reads", None)
    if log is None:
        return set()
    cached: dict[uuid.UUID, set[uuid.UUID]] = getattr(request.state, "read_pages", {})
    if case_id not in cached:  # one look for the whole answer
        me = await person_id(conn)
        cached[case_id] = await log.read_page_ids(conn, case_id, me) & await log.own_read_page_ids(conn, case_id, me)
        request.state.read_pages = cached
    return cached[case_id]


_VISIBLE = (
    " where f.case_id = %s and f.status <> 'rejected'"
    " and (f.status in ('verified', 'edited') or f.page_id = any(%s::uuid[]))"
)
"""The entries a person may see (rule 3); its parameters: the case and the pages the person has read."""
_BASE = (
    "select f.id as fact_id, f.page_id, p.bundle_page_no as page_no, f.kind, f.fields, {value}, f.event_date,"
    " case when o.unknown then null else coalesce(o.at, (f.available_at at time zone 'UTC')::date,"
    " case when f.availability_basis is null then n.day end) end as available_at, f.status, f.version,"
    " p.source_type as source, f.bbox, f.date_basis, w.n as first_word_n,"
    " coalesce(f.availability_basis, n.basis) as stored_basis,"
    " case when o.unknown is null then null when o.unknown then 'unknown' else 'set' end as override,"
    f" exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = '{RECHECK}') as needs_recheck"
    " from app.facts f join app.pages p on p.id = f.page_id"
    " left join unnest(%s::uuid[], %s::date[], %s::text[]) n(fact_id, day, basis) on n.fact_id = f.id"
    " left join app.ocr_words w on w.page_id = f.page_id and w.word_id = f.word_ids[1]"
    " left join lateral (select ao.available_at::date as at, ao.unknown from app.availability_overrides ao"
    "   where ao.case_id = f.case_id and ao.fact_id = f.id order by ao.created_at desc, ao.id desc limit 1) o on true"
    f"{_VISIBLE}"
)
_COUNTED = (
    "select f.id as fact_id, f.kind, f.event_date, f.status from app.facts f join app.pages p on p.id = f.page_id"
    f"{_VISIBLE}"
)
"""The same entries with only what the totals count, without working out each one's first word and arrival."""
# A list of the case is read once and looked up for every entry. `is true` keeps the planner from turning the lookup
# into a join: where it takes a new case for a small one (its statistics are from before), that join reads the list
# again for each entry, and a long case then runs past the API's limit on one statement (ROUGH-019).
_LINKED = (
    "(s.fact_id in (select l.fact_id from app.fact_question_links l"
    " where l.case_id = %s and l.status = 'confirmed')) is true"
)
_LINKED_TO = (
    "(s.fact_id in (select l.fact_id from app.fact_question_links l"
    " where l.case_id = %s and l.status = 'confirmed' and l.question_id = %s)) is true"
)
_FLAGGED = (
    "(s.fact_id in (select unnest(x.evidence_fact_ids) from app.findings x"
    " where x.case_id = %s and x.status = 'open')) is true"
)
_NOT_LINKED = f"not ({_LINKED}) and not (s.kind = any(%s::text[]) and coalesce(s.event_date = any(%s::date[]), false))"
"""No confirmed link, and no question names the visit (the parameters: the case, visit kinds, named days; U-075)."""
_FAR = date.max
"""Stands in for "no day" when ordering: entries with no day come last."""


NamedVisits = tuple[Sequence[str], Sequence[date]]
"""Visit kinds and the days of them a confirmed question names."""


@dataclass(frozen=True)
class Filters:
    """What the timeline narrows to; every part is optional and all of them are applied in SQL."""

    since: date | None = None
    until: date | None = None
    status: str | None = None
    question_id: uuid.UUID | None = None
    only: str | None = None
    as_seen_on: date | None = None
    bounds: tuple[date, date] | None = None
    """Leave out entries dated outside these days (undated entries stay); with `outside`, only those."""
    outside: bool = False
    named: NamedVisits = ((), ())
    """The visits a question names, which `only=not_linked` leaves out (U-075)."""


@dataclass(frozen=True)
class After:
    """Where the last page ended, in the date order the timeline lists entries (day, page, own date, id)."""

    day: date
    page_no: int
    event_date: date
    fact_id: uuid.UUID


def chrono_key(fact: SeenFact) -> tuple[date, int, date, uuid.UUID]:
    """Dated entries by day (the date the record shows, else when it arrived), then page; no day last."""
    return (fact.event_date or fact.available_at or _FAR, fact.page_no, fact.event_date or _FAR, fact.fact_id)


def _where(case_id: uuid.UUID, f: Filters, after: After | None) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    args: list[Any] = []
    if f.bounds is not None:
        where.append(
            "(s.event_date < %s or s.event_date > %s)"
            if f.outside
            else "(s.event_date is null or s.event_date between %s and %s)"
        )
        args += f.bounds
    if f.since is not None:
        where.append("s.event_date >= %s")
        args.append(f.since)
    if f.until is not None:
        where.append("s.event_date <= %s")
        args.append(f.until)
    if f.status == "verified":
        where.append("s.status in ('verified', 'edited')")
    elif f.status is not None:
        where.append("s.status = %s")
        args.append(f.status)
    if f.as_seen_on is not None:
        where.append("s.available_at <= %s")
        args.append(f.as_seen_on)
    if f.only == "not_linked":
        where.append(_NOT_LINKED)
        args += [case_id, list(f.named[0]), list(f.named[1])]
    elif f.only == "things_to_look":
        where.append(_FLAGGED)
        args.append(case_id)
    if f.question_id is not None:
        where.append(_LINKED_TO)
        args += [case_id, f.question_id]
    if after is not None:
        where.append(
            "(coalesce(s.event_date, s.available_at, %s::date), s.page_no, coalesce(s.event_date, %s::date), s.fact_id)"
            " > (%s::date, %s, %s::date, %s)"
        )
        args += [_FAR, _FAR, after.day, after.page_no, after.event_date, after.fact_id]
    return where, args


async def visible_facts(
    request: Request,
    conn: AsyncConnection,
    case_id: uuid.UUID,
    filters: Filters | None = None,
    *,
    limit: int | None = None,
    after: After | None = None,
    dated_only: bool = False,
) -> list[SeenFact]:
    """The facts the person may see that pass `filters`. With `limit` or `after`, in timeline order a page at a time."""
    read = await read_pages(request, conn, case_id)
    where, args = _where(case_id, filters or Filters(), after)
    if dated_only:
        where.append("s.event_date is not null")
    paged = limit is not None or after is not None
    order = (
        "coalesce(s.event_date, s.available_at, %s::date), s.page_no, coalesce(s.event_date, %s::date), s.fact_id"
        if paged
        else "s.event_date nulls last, s.page_no, s.fact_id"
    )
    base = _BASE.replace("{value}", await value_columns(conn))
    sql = f"select * from ({base}) s{' where ' + ' and '.join(where) if where else ''} order by {order}"
    params: list[Any] = [*await arrivals(request, conn, case_id), case_id, list(read)]
    # the placeholders run in text order: base, then the filters, then the order by
    params += args + ([_FAR, _FAR] if paged else [])
    if limit is not None:
        sql += " limit %s"
        params.append(limit)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, params)
        rows = await cur.fetchall()
    await open_rows(conn, lambda: services.current().words(), case_id, rows, id_key="fact_id")
    return [SeenFact(**row) for row in rows]


@dataclass(frozen=True)
class Totals:
    """Everything the person may see, before any filter: the numbers on the chips and the span of dates."""

    checked: int
    please_check: int
    things_to_look: int
    not_linked: int
    undated: int
    total: int
    first: date | None
    last: date | None
    doubtful: int = 0


async def totals(
    request: Request,
    conn: AsyncConnection,
    case_id: uuid.UUID,
    bounds: tuple[date, date] | None = None,
    named: NamedVisits = ((), ()),
) -> Totals:
    """With `bounds`, the span of dates leaves out entries dated outside them."""
    read = await read_pages(request, conn, case_id)
    sql = (
        "select count(*) filter (where s.status in ('verified', 'edited')),"
        " count(*) filter (where s.status not in ('verified', 'edited')),"
        f" count(*) filter (where {_FLAGGED}),"
        f" count(*) filter (where {_NOT_LINKED}),"
        " count(*) filter (where s.event_date is null), count(*),"
        " min(s.event_date) filter (where s.event_date between %s and %s),"
        " max(s.event_date) filter (where s.event_date between %s and %s),"
        " count(*) filter (where s.event_date < %s or s.event_date > %s)"
        f" from ({_COUNTED}) s"
    )
    earliest, latest = bounds or (date.min, date.max)
    params: list[Any] = [case_id, case_id, list(named[0]), list(named[1])]
    cur = await conn.execute(sql, params + [earliest, latest] * 3 + [case_id, list(read)])
    row = await cur.fetchone()
    assert row is not None
    return Totals(*row)


async def visit_days(conn: AsyncConnection, case_id: uuid.UUID, kinds: Sequence[str]) -> list[date]:
    """Every day with an entry of these kinds."""
    cur = await conn.execute(
        "select distinct event_date from app.facts where case_id = %s and kind = any(%s) and event_date is not null",
        (case_id, list(kinds)),
    )
    return [r[0] for r in await cur.fetchall()]


async def linked_questions(
    conn: AsyncConnection, case_id: uuid.UUID, fact_ids: list[uuid.UUID] | None = None
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Confirmed question links by fact; with `fact_ids`, only for those facts."""
    cur = await conn.execute(
        "select fact_id, question_id from app.fact_question_links where case_id = %s and status = 'confirmed'"
        " and (%s::uuid[] is null or fact_id = any(%s::uuid[])) order by created_at, id",
        (case_id, fact_ids, fact_ids),
    )
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for fact_id, question_id in await cur.fetchall():
        out.setdefault(fact_id, []).append(question_id)
    return out


def summary_of(fact: SeenFact) -> str | None:
    """An entry's words as one line: the words copied from the page, whole (the screen wraps or folds them)."""
    return " ".join((fact.value or "").split()) or None


async def flagged_facts(conn: AsyncConnection, case_id: uuid.UUID) -> set[uuid.UUID]:
    """Facts an open finding rests on."""
    cur = await conn.execute(
        "select distinct unnest(evidence_fact_ids) from app.findings where case_id = %s and status = 'open'",
        (case_id,),
    )
    return {r[0] for r in await cur.fetchall()}
