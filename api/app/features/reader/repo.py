"""SQL for slice B's tables (`page_reads`, `fact_verifications`, `fact_flags`) and its writes on `pages` and `facts`.

Every function runs on the request's or job's connection, so row-level security applies (ADR 0013).
"""

from __future__ import annotations

import json
import os
import re
import uuid
from array import array
from collections.abc import Mapping, Sequence
from datetime import datetime
from itertools import groupby
from typing import Any, NamedTuple

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core.ai import provenance
from app.core.config import env_bool, focus_obligations_on, pipeline_progressive_ready
from app.core.contracts.document_words import (
    Correction,
    apply_corrections,
    box,
    correction_purpose,
    current_corrections,
    open_words,
    read_as_corrected,
    word_purpose,
)
from app.core.contracts.fact_flags import POINTS, RECHECK
from app.core.contracts.fact_values import open_rows, open_value, seal_value, sealing_ready, value_columns
from app.core.contracts.pipeline import transcription_purpose
from app.core.contracts.review_obligations import open_obligations
from app.core.contracts.set_aside import not_set_aside_sql
from app.core.crypto import CaseCrypto
from app.features.reader.search_cache import CaseWords, PageWords
from app.features.reader.set_aside import CONFIRMED_COPY


async def record_read(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    dwell_seconds: int,
    via: str = "page",
    version: uuid.UUID | None = None,
) -> None:
    """Append one read to the case's read log (the database numbers, times and hashes it). `version` is the page
    picture the person was sent."""
    await conn.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via, source_version_id)"
        " values (%s, %s, %s, %s, %s, %s)",
        (case_id, page_id, person_id, dwell_seconds, via, version),
    )


_READ_ONCE_LOCK = 7410203  # one reader of one page at a time (the log's own per-case lock is taken after this one)


async def record_read_once(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    dwell_seconds: int,
    via: str = "page",
    version: uuid.UUID | None = None,
) -> bool:
    """Append a read only when this person has none for this version of the page in this case (cases can share a bundle,
    ADR 0034), also when two requests race: the second waits for the first to commit, then finds its row. The named
    expert's read from before they were that does not count, so it is made again. True when a row was added."""
    await conn.execute("select pg_advisory_xact_lock(%s, hashtext(%s))", (_READ_ONCE_LOCK, f"{page_id}:{person_id}"))
    cur = await conn.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via, source_version_id)"
        " select %s, %s, %s, %s, %s, %s"
        " where not exists (select 1 from app.page_reads where case_id = %s and page_id = %s and person_id = %s"
        " and source_version_id is not distinct from %s and (counts_for_citing or not exists"
        " (select 1 from app.cases where id = %s and named_expert_id = %s)))"
        " returning 1",
        (case_id, page_id, person_id, dwell_seconds, via, version)
        + (case_id, page_id, person_id, version, case_id, person_id),
    )
    return await cur.fetchone() is not None


class PictureVersion(NamedTuple):
    """A source version of a page (0250). `case_id` is the case that holds it, which may share the bundle."""

    id: uuid.UUID
    case_id: uuid.UUID
    current: bool
    legacy: bool


async def picture_version(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, version_id: uuid.UUID | None = None
) -> PictureVersion | None:
    """That version of the page, or its current one; None when the page has no such version."""
    cur = await conn.execute(
        "select id, case_id, is_current, legacy from app.page_source_version_for(%s, %s, %s)",
        (case_id, page_id, version_id),
    )
    row = await cur.fetchone()
    return None if row is None else PictureVersion(*row)


async def record_served(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, person_id: uuid.UUID, version: uuid.UUID
) -> None:
    """The receipt: this person is sent this version of the page's picture at full size (the first time only).
    `case_id` is the case that holds the version."""
    await conn.execute(
        "insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id)"
        " values (%s, %s, %s, %s) on conflict (page_id, person_id, source_version_id) do nothing",
        (page_id, case_id, person_id, version),
    )


async def was_served(conn: AsyncConnection, page_id: uuid.UUID, person_id: uuid.UUID, version: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.page_pictures_served"
        " where page_id = %s and person_id = %s and source_version_id = %s)",
        (page_id, person_id, version),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def version_shown(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, person_id: uuid.UUID
) -> uuid.UUID | None:
    """The page's current version when this person has been sent it, for a read made without the picture's button."""
    now = await picture_version(conn, case_id, page_id)
    return now.id if now and await was_served(conn, page_id, person_id, now.id) else None


async def has_read_before(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    version: PictureVersion | None,
) -> bool:
    """Whether an earlier read stands for a page whose present picture (`version`) this person has not been sent: one
    that names no picture, while the page still has the picture it had when versions began, or has no version. Never
    while the named expert owes that picture a read."""
    if version is not None and not version.legacy:
        return False
    cur = await conn.execute(
        "select exists (select 1 from app.page_reads where case_id = %s and page_id = %s and person_id = %s"
        " and source_version_id is null)",
        (case_id, page_id, person_id),
    )
    row = await cur.fetchone()
    if not (row and row[0]):
        return False
    return version is None or not await owed(conn, case_id, person_id, version.id)


async def unsorted_entries(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> list[uuid.UUID]:
    """Entries with no score for the focus version, in page order: made after the sorting (a split) or not yet reached.
    Entries of a page set aside are left out: they are not to be read."""
    cur = await conn.execute(
        "select e.id from app.record_entries e join app.pages p on p.id = e.page_id"
        f" where e.bundle_id = (select bundle_id from app.cases where id = %s) and {not_set_aside_sql()}"  # noqa: S608
        " and not exists (select 1 from app.entry_focus_scores s where s.entry_id = e.id and s.focus_version_id = %s)"
        " order by p.bundle_page_no, e.first_n",
        (case_id, focus_version_id),
    )
    return [row[0] for row in await cur.fetchall()]


async def has_read(conn: AsyncConnection, case_id: uuid.UUID, page_no: int, person_id: uuid.UUID) -> bool:
    """Any read of the page at all, to decide whether to record one. Never to show facts: that is rule 3's
    `core.contracts.reading.PageReads.has_read`."""
    cur = await conn.execute(
        "select exists (select 1 from app.page_reads r join app.pages p on p.id = r.page_id"
        " where r.case_id = %s and p.bundle_page_no = %s and r.person_id = %s)",
        (case_id, page_no, person_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def citing_read_page_ids(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> set[uuid.UUID]:
    cur = await conn.execute(
        "select distinct page_id from app.page_reads where case_id = %s and person_id = %s and counts_for_citing",
        (case_id, person_id),
    )
    return {r[0] for r in await cur.fetchall()}


# Pages (S09) ---------------------------------------------------------------------------------------

DEFAULT_SECONDS_PER_PAGE = 20

# The person's reads of the page `p` for the case `c`: a read in another case on the same bundle is not one here.
_MY_READS = """select 1 from app.page_reads r
                   where r.case_id = c.id and r.page_id = p.id and r.person_id = %(person)s"""

_PAGE_COLUMNS = f"""
    p.bundle_page_no, p.id, p.source_type,
    exists ({_MY_READS}) as read,
    case when c.period_start is null or c.period_end is null then null
         else coalesce((select bool_or(d between c.period_start and c.period_end)
                        from app.page_analysis a, unnest(a.printed_dates) d where a.page_id = p.id), false)
    end as in_period,
    p.unreadable,
    (select o.bundle_page_no from app.pages o where o.id = p.duplicate_of_page_id) as duplicate_of_page_no,
    coalesce((select t.degrees from app.page_turns t where t.page_id = p.id), 0) as turn
"""

_DETAIL_COLUMNS = """,
    p.rotation, p.relevance, p.needs_clearer_copy, c.period_start, c.period_end,
    (select s.bundle_page_no from app.pages s where s.id = p.superseded_by_page_id) as superseded_by_page_no,
    p.handwriting, p.transcribed_by_expert_text is not null as has_transcription,
    (select min(r.at) from app.page_reads r
     where r.case_id = c.id and r.page_id = p.id and r.person_id = %(person)s) as first_read_at
"""

_FILTERS = {
    None: "",
    "unread": f"and {not_set_aside_sql('p')} and not exists ({_MY_READS})",
    "period": """and c.period_start is not null and c.period_end is not null and exists (
                   select 1 from app.page_analysis a, unnest(a.printed_dates) d
                   where a.page_id = p.id and d between c.period_start and c.period_end)""",
    "source": "and p.source_type is not distinct from %(source)s",
}


async def list_pages(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    person_id: uuid.UUID,
    *,
    filter: str | None,
    source: str | None,
    cursor: int,
    limit: int,
) -> list[dict[str, Any]]:
    """The case's pages after `cursor` in page order (at most `limit`), as the person sees them."""
    cur = await conn.execute(
        f"""select {_PAGE_COLUMNS} from app.pages p join app.cases c on c.id = %(case)s
            where p.bundle_id = c.bundle_id and not p.quarantined and p.bundle_page_no > %(cursor)s {_FILTERS[filter]}
            order by p.bundle_page_no limit %(limit)s""",  # noqa: S608 (fixed fragments only)
        {"case": case_id, "person": person_id, "source": source, "cursor": cursor, "limit": limit},
    )
    return [_row(cur, r) for r in await cur.fetchall()]


async def page(conn: AsyncConnection, case_id: uuid.UUID, page_no: int, person_id: uuid.UUID) -> dict[str, Any] | None:
    """One page the person may see (not set aside), with its details; None when there is none. `read` is of the picture
    the page has now: after a new one the page is to be read again, or its suggestions would stay shut (rule 3)."""
    cur = await conn.execute(
        f"""select {_PAGE_COLUMNS} {_DETAIL_COLUMNS}, p.image_path, p.duplicate_of_page_id,
                   {CONFIRMED_COPY} as is_confirmed_copy
            from app.pages p join app.cases c on c.id = %(case)s
            where p.bundle_id = c.bundle_id and p.bundle_page_no = %(page_no)s and not p.quarantined""",  # noqa: S608
        {"case": case_id, "page_no": page_no, "person": person_id},
    )
    row = await cur.fetchone()
    if row is None:
        return None
    found = _row(cur, row)
    if found["read"]:
        found["read"] = await _read_now(conn, case_id, found["id"], person_id)
    return found


async def _read_now(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Whether a read of this page (there is one) is of its present picture. One that names no picture is, while the
    picture is the one the page had when versions began; any read is, of a page with no version. Neither is while the
    named expert still owes that picture a read (`owed`)."""
    version = await picture_version(conn, case_id, page_id)
    if version is None:
        return True
    cur = await conn.execute(
        "select coalesce(bool_or(source_version_id = %(version)s and counts_for_citing), false),"
        " coalesce(bool_or(source_version_id = %(version)s), false),"
        " coalesce(bool_or(source_version_id is null), false)"
        " from app.page_reads where case_id = %(case)s and page_id = %(page)s and person_id = %(person)s",
        {"version": version.id, "case": case_id, "page": page_id, "person": person_id},
    )
    row = await cur.fetchone()
    counts, of_this_picture, names_no_picture = row if row else (False, False, False)
    if counts:
        return True
    if not (of_this_picture or names_no_picture and version.legacy):
        return False
    return not await owed(conn, case_id, person_id, version.id)


async def is_named_expert(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Only their read ends an obligation."""
    cur = await conn.execute("select 1 from app.cases where id = %s and named_expert_id = %s", (case_id, person_id))
    return await cur.fetchone() is not None


async def owed(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """With `FOCUS_OBLIGATIONS` on: whether this person is the named expert and that picture has an open obligation.
    A read that names no picture, or was made before they became the named expert, never ends one, so the page must be
    read again."""
    if not focus_obligations_on():
        return False
    if not await is_named_expert(conn, case_id, person_id):
        return False
    return any(o.source_version_id == version_id for o in await open_obligations(conn, case_id))


async def page_facts(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, crypto: CaseCrypto | None = None
) -> list[dict[str, Any]]:
    """The page's facts in reading order, including ones the expert marked not right (so that can be undone).
    One the system withdrew (a duplicate, a page read again) was refused by nobody, so it is not shown or counted."""
    cur = await conn.execute(
        f"""select {await _fact_columns(conn)}
           from app.facts f where f.case_id = %(case)s and f.page_id = %(page)s and f.withdrawn_reason is null
           order by (f.bbox ->> 'y0')::float nulls last, f.created_at, f.id""",  # noqa: S608 (fixed fragment)
        {"case": case_id, "page": page_id, **_FLAGS},
    )
    facts = [_row(cur, r) for r in await cur.fetchall()]
    await _opened(conn, crypto, case_id, facts)
    for f in facts:
        f["related"] = [
            {
                "fact_id": o["id"],
                "kind": o["kind"],
                "value": o["value"],
                "event_date": o["event_date"],
                "status": o["status"],
                "date_to_check": o["status"] == "suggested" and o["date_basis"] == "please_check",
            }
            for o in facts
            if o is not f
            and f["event_date"] is not None
            and o["event_date"] == f["event_date"]
            and o["kind"] != f["kind"]
            and o["status"] != "rejected"
        ][:3]
    return facts


async def page_reassigned(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    """True when a fact on the page is `suggested` and its latest log row is the system's `reset`: the named
    expert changed and the check went back to be done again (migration 0031)."""
    cur = await conn.execute(
        """select exists (
             select 1 from app.facts f
             where f.case_id = %(case)s and f.page_id = %(page)s and f.status = 'suggested'
               and (select v.action from app.fact_verifications v where v.fact_id = f.id
                    order by v.seq desc limit 1) = 'reset')""",
        {"case": case_id, "page": page_id},
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def page_needs_check(conn: AsyncConnection, page_id: uuid.UUID) -> bool:
    """True when the pipeline flagged this page as one a person must check by hand (false if no row)."""
    cur = await conn.execute("select needs_human from app.page_analysis where page_id = %s", (page_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def progress(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> tuple[int, int, int]:
    """(pages read, pages, seconds left), of the pages that are not set aside. Each unread page takes the person's
    median dwell for its kind of source, else their median over every page, else `DEFAULT_SECONDS_PER_PAGE`."""
    cur = await conn.execute(
        f"""with shown as (select p.id, p.source_type from app.pages p
                    where p.bundle_id = (select bundle_id from app.cases where id = %(case)s)
                      and {not_set_aside_sql("p")}),
                mine as (select s.source_type, r.page_id, r.dwell_seconds from app.page_reads r
                         join shown s on s.id = r.page_id where r.case_id = %(case)s and r.person_id = %(person)s),
                pace as (select source_type, percentile_cont(0.5) within group (order by dwell_seconds) as m
                         from mine group by source_type),
                overall as (select percentile_cont(0.5) within group (order by dwell_seconds) as m from mine)
           select (select count(distinct page_id) from mine), (select count(*) from shown),
                  coalesce((select sum(coalesce(pace.m, overall.m, %(default)s))
                            from shown s cross join overall
                            left join pace on pace.source_type is not distinct from s.source_type
                            where not exists (select 1 from mine m where m.page_id = s.id)), 0)""",
        {"case": case_id, "person": person_id, "default": DEFAULT_SECONDS_PER_PAGE},
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), round(row[2])


async def progress_many(
    conn: AsyncConnection, case_ids: list[uuid.UUID], person_id: uuid.UUID
) -> dict[uuid.UUID, tuple[int, int, int]]:
    """`progress` for many cases in one query: case id -> (pages read, pages, seconds left)."""
    cur = await conn.execute(
        f"""with shown as (select c.id as case_id, p.id, p.source_type from app.cases c
                    join app.pages p on p.bundle_id = c.bundle_id and {not_set_aside_sql("p")}
                    where c.id = any(%(cases)s)),
                mine as (select s.case_id, s.source_type, r.page_id, r.dwell_seconds from app.page_reads r
                         join shown s on s.id = r.page_id and s.case_id = r.case_id
                         where r.person_id = %(person)s),
                pace as (select case_id, source_type, percentile_cont(0.5) within group (order by dwell_seconds) as m
                         from mine group by case_id, source_type),
                overall as (select case_id, percentile_cont(0.5) within group (order by dwell_seconds) as m
                            from mine group by case_id)
           select c.id,
                  (select count(distinct page_id) from mine where mine.case_id = c.id),
                  (select count(*) from shown where shown.case_id = c.id),
                  coalesce((select sum(coalesce(pace.m, (select o.m from overall o where o.case_id = c.id),
                                                %(default)s))
                            from shown s
                            left join pace on pace.case_id = s.case_id
                                          and pace.source_type is not distinct from s.source_type
                            where s.case_id = c.id
                              and not exists (select 1 from mine m
                                              where m.page_id = s.id and m.case_id = s.case_id)), 0)
           from app.cases c where c.id = any(%(cases)s)""",
        {"cases": case_ids, "person": person_id, "default": DEFAULT_SECONDS_PER_PAGE},
    )
    return {r[0]: (int(r[1]), int(r[2]), round(r[3])) for r in await cur.fetchall()}


def _row(cur: Any, row: tuple[Any, ...]) -> dict[str, Any]:
    got = {d.name: v for d, v in zip(cur.description, row, strict=True)}
    return got


_WHOLE_DATE = re.compile(r"^\W*\d+[-/. ]([0-9]{1,2}|[^\W\d_]{3,})[-/. ]\d+\W*$")
_DIGIT = re.compile("[0-9]")


def _figures(word_ids: list[str], date_word_ids: list[str], value: str | None, fields: dict[str, Any]) -> set[str]:
    """The cited words that carry a figure (and the date's words): where the value's words match the cited ones one
    for one, a word's own part of the value; else the whole value. Also every cited word when a detail holds a figure,
    not a whole date, that the value does not print."""
    if value is None:
        return set(date_word_ids)
    said = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in fields.values() if v is not None]
    detail = any(_DIGIT.search(x) and not _WHOLE_DATE.search(x) and x not in value for x in said)
    parts = re.split(r"\s+", value)
    matched = len(parts) == len(word_ids)
    cited = {w for n, w in enumerate(word_ids) if detail or _DIGIT.search(parts[n] if matched else value)}
    return cited | set(date_word_ids)


async def _opened(
    conn: AsyncConnection, crypto: CaseCrypto | None, case_id: uuid.UUID, rows: list[dict[str, Any]]
) -> None:
    """Opens each row's value and then says which of its words are unsure."""
    await open_rows(conn, crypto, case_id, rows, keep_sealed=True)
    for row in rows:
        figures = _figures(row["word_ids"], row.pop("date_word_ids"), row["value"], row["fields"])
        low = set(row.pop("low_word_ids"))
        row["unsure_word_ids"] = [w for w in row.pop("doubted_word_ids") if w in low or w in figures]
        row["unsure_words"] = bool(row["unsure_word_ids"])


# How a date the expert typed is labelled (not a date read from the page). Foundation: add the same constant
# beside DATE_BASIS_PRINTED in core/contracts/fact_dates.py and import it from there.
DATE_BASIS_EXPERT = "expert_entered"

# Checking facts (S09) ------------------------------------------------------------------------------

# `flagged` is the Points against flag only; `needs_recheck` is "Please check" after a page is read
# again, or on a suggestion the reading job doubted.
# The check a fact stands on. After "Not right" is undone (0240) that is the check from before it, not the undo.
_LATEST_CHECK = """from app.fact_verifications v where v.fact_id = f.id and v.action not in ('reset', 'undo')
        and v.reason is distinct from 'repair_0241'
        and (f.status = 'rejected' or v.action <> 'not_right') order by v.seq desc limit 1"""
_DOUBTED = """array(select u.word_id from (select w.word_id, min(w.i) as i from (
            select t.word_id, t.i from unnest(f.word_ids) with ordinality as t(word_id, i)
            union all select d.word_id, 10000 + d.i from unnest(f.date_word_ids) with ordinality as d(word_id, i)
          ) w group by w.word_id) u
          where exists (select 1 from app.ocr_words o where o.page_id = f.page_id and o.word_id = u.word_id
            and {doubt}) and not exists (select 1 from app.word_corrections c
            where c.page_id = f.page_id and c.superseded_at is null and u.word_id = any (c.word_ids))
          order by u.i)"""
# Which of the cited words (and the date's) the computer may have misread. A handwritten one counts only where it is a
# figure, which `_figures` decides in code: the value may be sealed, so SQL never looks at it.
_FACT_COLUMNS = f"""f.id, f.kind, f.fields, f.word_ids, f.date_word_ids, f.bbox, f.event_date, f.date_basis, f.status,
    f.version,
    {_DOUBTED.format(doubt="(o.confidence < %(unsure)s or o.handwritten)")} as doubted_word_ids,
    {_DOUBTED.format(doubt="o.confidence < %(unsure)s")} as low_word_ids,
    exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = %(points)s) as flagged,
    exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = %(recheck)s) as needs_recheck,
    exists (select 1 from app.word_corrections c where c.page_id = f.page_id and c.superseded_at is null
            and c.word_ids && f.word_ids) as cites_correction,
    case when f.status = 'rejected' and f.withdrawn_reason is null
         then app.fact_status_before_rejection(f.id) is not null else false end as can_undo_not_right,
    case when f.status <> 'suggested' then (select v.person_id {_LATEST_CHECK}) end as verified_by,
    case when f.status <> 'suggested' then (select v.at {_LATEST_CHECK}) end as verified_at"""
# A cited word read with less confidence than this is said to be unsure (U-067). So is a handwritten word that gives a
# figure or the fact's date, whatever its confidence: "8.9" read as "89" is read with confidence (BLOCKS-004). The
# words are sealed, so a figure is told from the fact's value, word by word when it has as many words as it cites.
UNSURE_BELOW = 0.6
_FLAGS = {"points": POINTS, "recheck": RECHECK, "unsure": UNSURE_BELOW}


async def _fact_columns(conn: AsyncConnection) -> str:
    """What a fact is read with: `_row`'s columns and the value as it is stored (opened by the caller)."""
    return f"{_FACT_COLUMNS}, {await value_columns(conn)}"


async def fact(
    conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID, crypto: CaseCrypto | None = None
) -> dict[str, Any] | None:
    """A fact on a page that is not set aside, with its page's id, number and clearer copy."""
    cur = await conn.execute(
        f"""select {await _fact_columns(conn)}, f.page_id, p.bundle_page_no as page_no, p.superseded_by_page_id,
                f.withdrawn_reason
            from app.facts f join app.pages p on p.id = f.page_id
            where f.case_id = %(case)s and f.id = %(fact)s and not p.quarantined""",  # noqa: S608
        {"case": case_id, "fact": fact_id, **_FLAGS},
    )
    row = await cur.fetchone()
    if row is None:
        return None
    found = _row(cur, row)
    await _opened(conn, crypto, case_id, [found])
    return found


async def page_reading(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, page_id: uuid.UUID
) -> tuple[dict[str, str], list[Correction]]:
    """The computer's reading of the page's words in reading order, unsealed (kept in memory only, never
    logged), and the expert's current readings of misread words on it (decision 0018)."""
    cur = await conn.execute("select word_id, text from app.ocr_words where page_id = %s order by n", (page_id,))
    words = {
        w: (await crypto.decrypt(conn, case_id, bytes(t), purpose=word_purpose(page_id, w))).decode()
        for w, t in await cur.fetchall()
    }
    corrections = await current_corrections(conn, crypto, case_id, [page_id])
    return words, corrections.get(page_id, [])


async def page_words(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, page_id: uuid.UUID
) -> dict[str, str]:
    """The page's words in reading order with the expert's current readings in place."""
    return apply_corrections(*await page_reading(conn, crypto, case_id, page_id))


def replacing(corrections: list[Correction], new: Correction) -> list[Correction]:
    """The current readings once `new` replaces every one sharing a word with it."""
    return [c for c in corrections if not set(c[0]) & set(new[0])] + [new]


async def fact_reading(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, page_id: uuid.UUID, word_ids: list[str]
) -> dict[str, str]:
    """What the words a fact cites say, in reading order, read as `core/contracts/document_words.cited_words`
    reads them (the anchor rule there)."""
    words, corrections = await page_reading(conn, crypto, case_id, page_id)
    read = apply_corrections(words, corrections, cited=word_ids)
    return {w: t for w, t in read.items() if w in set(word_ids)}


async def corrected_words_near(conn: AsyncConnection, page_id: uuid.UUID, word_ids: list[str]) -> list[str]:
    """`word_ids` and every word of the current readings that share a word with them: the words whose
    reading changes when a new reading of `word_ids` replaces those."""
    cur = await conn.execute(
        "select coalesce(array_agg(distinct w), '{}') from app.word_corrections c, unnest(c.word_ids) w"
        " where c.page_id = %s and c.superseded_at is null and c.word_ids && %s",
        (page_id, word_ids),
    )
    row = await cur.fetchone()
    return sorted(set(word_ids) | set(row[0] if row else []))


async def served_fact_cites(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, word_ids: list[str]) -> bool:
    """Whether a fact cited in a served (or later withdrawn) report cites any of the words (rule 8)."""
    cur = await conn.execute(
        "select exists (select 1 from app.facts f join app.citations c on c.fact_id = f.id"
        " join app.report_versions v on v.id = c.report_version_id"
        " where f.case_id = %s and f.page_id = %s and f.word_ids && %s and v.status in ('served', 'withdrawn'))",
        (case_id, page_id, word_ids),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def correction_cited(conn: AsyncConnection, page_id: uuid.UUID, word_ids: list[str]) -> uuid.UUID | None:
    """The latest current reading of any of the words, if any."""
    cur = await conn.execute(
        "select id from app.word_corrections where page_id = %s and superseded_at is null and word_ids && %s"
        " order by created_at desc, id desc limit 1",
        (page_id, word_ids),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def save_correction(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    word_ids: list[str],
    text: str,
    person_id: uuid.UUID,
) -> uuid.UUID:
    """Keep the expert's reading of the words, sealed with the case key; it replaces any current reading of
    any of the same words. The computer's reading in `ocr_words` is left as it is."""
    await conn.execute(
        "update app.word_corrections set superseded_at = now()"
        " where page_id = %s and superseded_at is null and word_ids && %s",
        (page_id, word_ids),
    )
    correction_id = uuid.uuid4()
    sealed = await crypto.encrypt(conn, case_id, text.encode(), purpose=correction_purpose(page_id, correction_id))
    await conn.execute(
        "insert into app.word_corrections (id, page_id, word_ids, text, person_id) values (%s, %s, %s, %s, %s)",
        (correction_id, page_id, word_ids, sealed, person_id),
    )
    return correction_id


def shows_unchanged(value: str, word_ids: Sequence[str], words: Mapping[str, str]) -> bool:
    """Rule 2 for a value nobody is changing: one unbroken run of the cited words shows it, or, with v4 on
    (`PIPELINE_LANES` or `PIPELINE_PROGRESSIVE_READY`), it is all the cited words in page order with nothing left
    over (the reading job keeps a fact whose words are apart on the page, `pipeline/point.py`). Each run is read on
    its own, so a sign never joins a number elsewhere. `words` is the page's, in page order. A value the expert
    types needs the run."""
    if provenance.supported(value, word_ids, words):
        return True
    if not (env_bool(os.environ, "PIPELINE_LANES") or pipeline_progressive_ready()):
        return False
    if provenance.has_hidden_characters(value) or any(w not in words for w in word_ids):
        return False
    cited, shown = set(word_ids), list[str]()
    for is_cited, run in groupby(words, key=cited.__contains__):
        if is_cited:
            read = provenance.atoms(" ".join(words[w] for w in run))
            if not read:
                return False
            shown += read
    return bool(shown) and provenance.atoms(value) == shown


async def flag_unsupported(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    word_ids: list[str],
    person_id: uuid.UUID,
    *,
    except_fact: uuid.UUID,
) -> None:
    """After a new reading of some words (pass the words of any reading it replaced too), flag "Please check"
    on every other checked fact citing them whose value those words no longer show (rule 2)."""
    cur = await conn.execute(
        f"select f.id, f.word_ids, {await value_columns(conn)} from app.facts f"  # noqa: S608 (fixed fragment)
        " where f.case_id = %s and f.page_id = %s and f.id <> %s and f.status in ('verified', 'edited')"
        " and f.word_ids && %s",
        (case_id, page_id, except_fact, word_ids),
    )
    rows = await cur.fetchall()
    if not rows:
        return
    words, corrections = await page_reading(conn, crypto, case_id, page_id)
    for fact_id, cited, plain, sealed in rows:
        value = await open_value(conn, crypto, case_id, fact_id, plain, sealed)
        if value is not None and not shows_unchanged(value, cited, apply_corrections(words, corrections, cited=cited)):
            await set_flag(conn, case_id, fact_id, RECHECK, person_id, on=True)


async def doubted_when_read(conn: AsyncConnection, fact_id: uuid.UUID) -> bool:
    """Whether the reading job marked the suggestion as it stored it (F149), before any check took the mark away."""
    cur = await conn.execute(
        "select exists (select 1 from app.fact_flag_history h join app.facts f on f.id = h.fact_id where f.id = %s"
        " and h.flagged_for = %s and h.flagged_by is null and h.flagged_at = f.created_at)",
        (fact_id, RECHECK),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def relied_on(conn: AsyncConnection, fact_id: uuid.UUID) -> bool:
    """Whether something written rests on the fact: a citation, a point or the Points against flag (0237)."""
    cur = await conn.execute("select app.fact_relied_on(%s)", (fact_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def hold_page_of(conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID) -> None:
    """Hold the row of the fact's page until this transaction ends, so that a page being read again (`store_words`
    changes the row, then settles the checked facts) comes wholly before or wholly after it. Every fact action takes
    it first: the page, then the fact, then the audit trail, the order a re-read and a page set aside take them in."""
    await conn.execute(
        "select 1 from app.pages p join app.facts f on f.page_id = p.id where f.id = %s and f.case_id = %s"
        " for share of p",
        (fact_id, case_id),
    )


async def hold_page(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> None:
    """`hold_page_of` for a set of facts of one page."""
    await conn.execute(
        "select 1 from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s for share",
        (case_id, page_no),
    )


async def hold_facts(conn: AsyncConnection, fact_ids: Sequence[uuid.UUID]) -> None:
    """Holds a set's facts, in one order, before the first check is logged: the log's and the audit trail's locks
    last to the end of the transaction, and someone holding one of the facts may be waiting for them."""
    await conn.execute("select 1 from app.facts where id = any(%s) order by id for no key update", (list(fact_ids),))


class BeforeRejection(NamedTuple):
    status: str | None  # from the check log (0240); None when it does not say the expert rejected the fact
    please_check: bool  # it had the flag, or a cited word may read differently now than when it was rejected
    read_again: bool  # the cited words were stored again since (or are gone), so its box may be elsewhere


async def before_rejection(conn: AsyncConnection, fact_id: uuid.UUID) -> BeforeRejection:
    """What a rejected fact was before it was marked not right, and what happened to its words since.

    A page read again stores its words anew and keeps none of the earlier reading, so whether they still read the
    same cannot be known: that asks for a check, as it does for a checked fact whose words are not found. A move to
    the clearer copy chose the words afresh, so only what came after it counts. A "not right" row the repair added
    (0241, reason `repair_0241`) is not a press: the time is the expert's own."""
    cur = await conn.execute(
        """with f as (select x.page_id, x.word_ids, (select max(v.at) from app.fact_verifications v
                        where v.fact_id = x.id and v.action in ('not_right', 'move')
                          and v.reason is distinct from 'repair_0241') as since
                      from app.facts x where x.id = %(fact)s),
             again as (select exists (select 1 from f cross join unnest(f.word_ids) w
                         left join app.ocr_words o on o.page_id = f.page_id and o.word_id = w
                         where o.word_id is null or o.created_at > f.since) as yes)
           select app.fact_status_before_rejection(%(fact)s), exists (
             select 1 from app.fact_flag_history h where h.fact_id = %(fact)s and h.flagged_for = %(recheck)s
               and h.at = (select v.at from app.fact_verifications v where v.fact_id = %(fact)s
                           and v.action = 'not_right' and v.reason is distinct from 'repair_0241'
                           order by v.seq desc limit 1))
             or again.yes or exists (
             select 1 from f join app.word_corrections c on c.page_id = f.page_id and c.word_ids && f.word_ids
             where c.created_at > f.since or c.superseded_at > f.since), again.yes
           from again""",
        {"fact": fact_id, "recheck": RECHECK},
    )
    row = await cur.fetchone()
    assert row is not None
    return BeforeRejection(*row)


async def change_fact(
    conn: AsyncConnection,
    fact_id: uuid.UUID,
    version: int,
    *,
    case_id: uuid.UUID,
    crypto: CaseCrypto,
    status: str,
    new_value: str | None = None,
    word_ids: list[str],
    page_id: uuid.UUID,
    bbox: Any,
    fields: dict[str, Any],
    event_date: Any,
    date_basis: str | None = None,
) -> dict[str, Any] | None:
    """Apply a check if the fact is still at `version` (the database bumps it); None when it moved on. `new_value`
    is a value the check changed (sealed here); without it the value stays stored as it is."""
    # A date the check leaves alone keeps how it was read; a date taken away takes its basis with it (PV-03).
    basis_sql = ", date_basis = %(date_basis)s" if date_basis is not None else ""
    if date_basis is None and event_date is None:
        # But a date that was refused stays marked, however the fact is checked, moved or put back.
        basis_sql = ", date_basis = case when f.event_date is null and f.date_basis = 'please_check'"
        basis_sql += " then f.date_basis end"
    value_sql, sealed = "", None
    if new_value is not None:
        if await sealing_ready(conn):
            sealed = await seal_value(conn, crypto, case_id, fact_id, new_value)
            value_sql = ", value = null, value_sealed = %(sealed)s"
        else:
            value_sql = ", value = %(value)s"
    cur = await conn.execute(
        f"""update app.facts f set status = %(status)s{value_sql}, word_ids = %(word_ids)s,
                page_id = %(page)s, bbox = %(bbox)s, fields = %(fields)s, event_date = %(event_date)s{basis_sql},
                date_word_ids = case when f.page_id = %(page)s and f.event_date is not distinct from %(event_date)s
                                     then f.date_word_ids else '{{}}' end
            where f.id = %(fact)s and f.version = %(version)s returning {await _fact_columns(conn)}""",  # noqa: S608
        {
            "status": status,
            "value": new_value,
            "sealed": sealed,
            "word_ids": word_ids,
            "page": page_id,
            "bbox": Jsonb(bbox) if bbox is not None else None,
            "fields": Jsonb(fields),
            "event_date": event_date,
            "date_basis": date_basis,
            "fact": fact_id,
            "version": version,
            **_FLAGS,
        },
    )
    row = await cur.fetchone()
    if row is None:
        return None
    after = _row(cur, row)
    await _opened(conn, crypto, case_id, [after])
    return after


async def _size(conn: AsyncConnection, page_id: uuid.UUID, polygons: dict[str, list[float]]) -> tuple[float, float]:
    """The page's size in its polygons' units: from the page analysis, else the furthest word."""
    cur = await conn.execute("select width, height from app.page_analysis where page_id = %s", (page_id,))
    size = await cur.fetchone()
    width = float(size[0]) if size and size[0] else max((x for p in polygons.values() for x in p[0::2]), default=1.0)
    height = float(size[1]) if size and size[1] else max((y for p in polygons.values() for y in p[1::2]), default=1.0)
    return width or 1.0, height or 1.0


async def word_box(conn: AsyncConnection, page_id: uuid.UUID, word_ids: list[str]) -> dict[str, float] | None:
    """The cited words' box as a share of the page (as slice A boxes facts); None when the words have no
    place on the picture (typed out by the expert)."""
    cur = await conn.execute("select word_id, polygon from app.ocr_words where page_id = %s", (page_id,))
    polygons = {w: [float(v) for v in p] for w, p in await cur.fetchall()}
    cited = [w for w in word_ids if w in polygons]
    if not cited or not any(v for w in cited for v in polygons[w]):
        return None
    return box(cited, polygons, *await _size(conn, page_id, polygons))


async def page_word_boxes(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, page_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Each word on the page in reading order: id, unsealed text (never logged) and its box as a share of
    the page, or None for a word with no place on the picture (typed out by the expert)."""
    cur = await conn.execute(
        "select word_id, text, polygon from app.ocr_words where page_id = %s order by n", (page_id,)
    )
    rows = await cur.fetchall()
    polygons = {w: [float(v) for v in p] for w, _, p in rows}
    width, height = await _size(conn, page_id, polygons)
    return [
        {
            "word_id": w,
            "text": (await crypto.decrypt(conn, case_id, bytes(t), purpose=word_purpose(page_id, w))).decode(),
            "box": box([w], polygons, width, height) if any(polygons[w]) else None,
        }
        for w, t, _ in rows
    ]


async def case_codes(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, Any] | None:
    """The case's pack codes (jurisdiction, case type, specialty)."""
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    return _row(cur, row) if row else None


async def log_check(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    person_id: uuid.UUID,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    reason: str | None = None,
    new_page_id: uuid.UUID | None = None,
    correction_id: uuid.UUID | None = None,
) -> datetime:
    """Append the check to the case's verification log (the database numbers and hashes it), with the
    expert's reading of misread words it relied on, if any. Returns the time it was logged."""
    # The log keeps the value as the fact stored it: a sealed one as its sealed copy, never in plain.
    old_sealed, new_sealed = before.get("value_sealed"), after.get("value_sealed")
    sealed_columns, sealed_marks, sealed_values = "", "", []
    if await sealing_ready(conn):
        sealed_columns, sealed_marks = ", old_value_sealed, new_value_sealed", ", %s, %s"
        sealed_values = [old_sealed, new_sealed]
    cur = await conn.execute(
        f"""insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value, new_value,
               old_fields, new_fields, old_word_ids, new_word_ids, old_page_id, new_page_id, reason, correction_id,
               old_event_date, new_event_date, old_date_basis, new_date_basis{sealed_columns})
           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s{sealed_marks})
           returning at""",  # noqa: S608 (fixed fragments)
        (
            case_id,
            before["id"],
            person_id,
            action,
            None if old_sealed else before["value"],
            None if new_sealed else after["value"],
            Jsonb(before["fields"]),
            Jsonb(after["fields"]),
            before["word_ids"],
            after["word_ids"],
            before["page_id"] if new_page_id else None,
            new_page_id,
            reason,
            correction_id,
            before.get("event_date"),
            after.get("event_date"),
            before.get("date_basis"),
            after.get("date_basis"),
            *sealed_values,
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


async def set_flag(
    conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID, flagged_for: str, person_id: uuid.UUID, on: bool
) -> bool:
    """Puts the flag on or takes it off; whether anything changed. A flag taken off is kept in
    `fact_flag_history` by the database (0228)."""
    if on:
        cur = await conn.execute(
            "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, %s, %s)"
            " on conflict (fact_id, flagged_for) do nothing",
            (case_id, fact_id, flagged_for, person_id),
        )
    else:
        cur = await conn.execute(
            "delete from app.fact_flags where fact_id = %s and flagged_for = %s", (fact_id, flagged_for)
        )
    return cur.rowcount > 0


async def page_id_by_no(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> uuid.UUID | None:
    cur = await conn.execute(
        "select id from app.pages where bundle_id = (select bundle_id from app.cases where id = %s) and bundle_page_no "
        "= %s and not quarantined",
        (case_id, page_no),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def unreadable_pages(conn: AsyncConnection, case_id: uuid.UUID) -> list[dict[str, Any]]:
    """The pages the computer couldn't read (not set aside), in page order, with what the expert has done."""
    cur = await conn.execute(
        f"""select p.bundle_page_no as page_no, p.id as page_id, p.source_type, p.handwriting, p.relevance,
                  p.transcribed_by_expert_text is not null as has_transcription, p.needs_clearer_copy,
                  {CONFIRMED_COPY} as is_copy,
                  exists (select 1 from app.page_replacements r where r.page_id = p.id) as has_clearer_copy
           from app.pages p
           where p.bundle_id = (select bundle_id from app.cases where id = %s) and p.unreadable and not p.quarantined
           order by p.bundle_page_no""",  # noqa: S608
        (case_id,),
    )
    return [_row(cur, r) for r in await cur.fetchall()]


async def hard_page_numbers(conn: AsyncConnection, case_id: uuid.UUID) -> list[int]:
    """Pages the pipeline flagged for a person to check that are not in `unreadable_pages` and that the expert
    has not typed out, set aside or marked as of no relevance (N-011)."""
    cur = await conn.execute(
        f"""select p.bundle_page_no from app.pages p join app.page_analysis a on a.page_id = p.id
           where p.bundle_id = (select bundle_id from app.cases where id = %s) and a.needs_human
             and not p.unreadable and {not_set_aside_sql()}
             and p.transcribed_by_expert_text is null and p.relevance is distinct from 'nothing'
           order by p.bundle_page_no""",  # noqa: S608
        (case_id,),
    )
    return [r[0] for r in await cur.fetchall()]


async def save_transcription(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    text: str,
    relevance: str | None,
) -> None:
    """Stores the expert's typing sealed with the case key (never plain, like every OCR word). The page holds
    the latest typing; every typing is also kept, with who and when (PV-12)."""
    sealed = await crypto.encrypt(conn, case_id, text.encode(), purpose=transcription_purpose(page_id))
    await conn.execute(
        "insert into app.page_transcriptions (page_id, person_id, text) values (%s, app.current_person_id(), %s)",
        (page_id, sealed),
    )
    if relevance is not None:
        await change_page(conn, page_id, {"relevance": relevance})
    await conn.execute("update app.pages set transcribed_by_expert_text = %s where id = %s", (sealed, page_id))


def _text(value: Any) -> str | None:
    return None if value is None else str(value).lower()


async def change_page(conn: AsyncConnection, page_id: uuid.UUID, changes: dict[str, Any]) -> bool:
    """Sets the given `relevance` and `needs_clearer_copy` (only those keys), keeping each earlier value with
    who changed it and when (PV-12). Returns whether anything changed."""
    keys = [k for k in changes if k in ("relevance", "needs_clearer_copy")]
    cur = await conn.execute("select relevance, needs_clearer_copy from app.pages where id = %s", (page_id,))
    old = await cur.fetchone()
    assert old is not None
    before = {"relevance": old[0], "needs_clearer_copy": old[1]}
    changed = [k for k in keys if before[k] != changes[k]]
    for k in changed:
        await conn.execute(
            "insert into app.page_changes (page_id, person_id, field, old_value, new_value)"
            " values (%s, app.current_person_id(), %s, %s, %s)",
            (page_id, k, _text(before[k]), _text(changes[k])),
        )
    if keys:
        sets = ", ".join(f"{k} = %({k})s" for k in keys)
        await conn.execute(f"update app.pages set {sets} where id = %(id)s", {**changes, "id": page_id})  # noqa: S608
    return bool(changed)


async def rotate(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, degrees: int) -> int | None:
    """Turns the page clockwise; its new rotation, or None when the case has no such page."""
    cur = await conn.execute(
        "update app.pages set rotation = (rotation + %s) %% 360"
        " where id = %s and bundle_id = (select bundle_id from app.cases where id = %s) and not quarantined returning "
        "rotation",
        (degrees, page_id, case_id),
    )
    row = await cur.fetchone()
    return None if row is None else int(row[0])


async def set_turn(conn: AsyncConnection, page_id: uuid.UUID, degrees: int, person_id: uuid.UUID) -> None:
    """Keeps how the page is turned for reading (one row per page, replaced). Nothing else changes."""
    await conn.execute(
        "insert into app.page_turns (page_id, degrees, person_id) values (%s, %s, %s)"
        " on conflict (page_id) do update set degrees = excluded.degrees, person_id = excluded.person_id,"
        " updated_at = now()",
        (page_id, degrees, person_id),
    )


async def pages_to_type(conn: AsyncConnection, case_ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, int]]:
    """(case, unreadable pages not yet typed out or sent for a clearer copy) where there are any."""
    cur = await conn.execute(
        f"""select c.id, count(*)::int from app.pages p
           join app.cases c on c.bundle_id = p.bundle_id
           where c.id = any(%s) and p.unreadable and not p.quarantined
             and p.transcribed_by_expert_text is null and not p.needs_clearer_copy
             and p.relevance is distinct from 'nothing' and not {CONFIRMED_COPY}
             and not exists (select 1 from app.page_replacements r where r.page_id = p.id)
           group by c.id""",  # noqa: S608
        (case_ids,),
    )
    return [(r[0], r[1]) for r in await cur.fetchall()]


# Finding words in the bundle (S09) -------------------------------------------------------------------


async def searchable_pages(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, tuple[int, uuid.UUID]]:
    """Each page that is not set aside: page id -> (page number, document id)."""
    cur = await conn.execute(
        "select id, bundle_page_no, document_id from app.pages where bundle_id = (select bundle_id from app.cases "
        "where id = %s) and not quarantined",
        (case_id,),
    )
    return {p: (int(n), d) for p, n, d in await cur.fetchall()}


async def search_version(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[object, ...]:
    """What the case's searchable words depend on, cheaply (no word is read): changes whenever pages are added or
    set aside, the words of a page are read again (OCR or the expert's own typing), or the expert's readings of
    misread words change. The search cache is valid only while this is unchanged."""
    cur = await conn.execute(
        "select count(*), count(*) filter (where p.text_source = 'expert'), coalesce(sum(p.ocr_confidence), 0)::float8,"
        " coalesce(sum(a.word_count), 0), max(a.updated_at)"
        " from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined",
        (case_id,),
    )
    pages = await cur.fetchone()
    cur = await conn.execute(
        "select count(*), max(greatest(c.created_at, coalesce(c.superseded_at, c.created_at)))"
        " from app.word_corrections c join app.pages p on p.id = c.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined",
        (case_id,),
    )
    corrections = await cur.fetchone()
    return (*(pages or ()), *(corrections or ()))


SEARCH_BATCH_PAGES = 200


async def search_words(conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID) -> CaseWords:
    """Every searchable word of the case as the expert reads it, opened a batch of pages at a time (each batch's
    opening runs in a thread), with each word's polygon and each page's size. Patient text: search cache only."""
    pages = await searchable_pages(conn, case_id)
    order = sorted(pages, key=lambda p: pages[p][0])
    out: dict[uuid.UUID, PageWords] = {}
    for start in range(0, len(order), SEARCH_BATCH_PAGES):
        batch = order[start : start + SEARCH_BATCH_PAGES]
        cur = await conn.execute(
            "select page_id, word_id, text, polygon from app.ocr_words where page_id = any (%s) order by page_id, n",
            (batch,),
        )
        rows = await cur.fetchall()
        texts = await open_words(conn, crypto, case_id, [(r[0], r[1], r[2]) for r in rows])
        polygons: dict[uuid.UUID, dict[str, list[float]]] = {}
        by_page: dict[uuid.UUID, list[tuple[str, str]]] = {}
        for (page, word, _, polygon), text in zip(rows, texts, strict=True):
            by_page.setdefault(page, []).append((word, text))
            polygons.setdefault(page, {})[word] = [float(v) for v in polygon or []]
        corrections = await current_corrections(conn, crypto, case_id, by_page)
        for page, words in by_page.items():
            read = read_as_corrected(words, corrections.get(page, []))
            places = polygons[page]
            poly: array = array("f")  # type: ignore[type-arg]
            for word, _ in read:
                poly.extend(places[word] if len(places[word]) == 8 else [0.0] * 8)
            out[page] = PageWords(ids=[w for w, _ in read], texts=[t.lower() for _, t in read], poly=poly)
    cur = await conn.execute(
        "select a.page_id, a.width, a.height from app.page_analysis a join app.pages p on p.id = a.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and a.width > 0 and a.height > 0",
        (case_id,),
    )
    sizes = {page: (float(wd), float(ht)) for page, wd, ht in await cur.fetchall() if page in out}
    return CaseWords(pages=out, sizes=sizes)


# The person's own bookmarks and notes (S09) ---------------------------------------------------------


def note_purpose(page_id: uuid.UUID, person_id: uuid.UUID) -> str:
    """The purpose each private note is sealed under."""
    return f"page_notes/{page_id}/{person_id}"


async def keep_note(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    bookmarked: bool,
    note: str,
) -> Any:
    """Keeps the person's bookmark and note for the page (one row, replaced); clearing both removes it.
    Returns when it was kept (None once removed). The note is sealed and never logged."""
    if not bookmarked and not note:
        await conn.execute("delete from app.page_notes where page_id = %s and person_id = %s", (page_id, person_id))
        return None
    sealed = (
        await crypto.encrypt(conn, case_id, note.encode(), purpose=note_purpose(page_id, person_id)) if note else None
    )
    cur = await conn.execute(
        "insert into app.page_notes (page_id, person_id, bookmarked, note) values (%s, %s, %s, %s)"
        " on conflict (page_id, person_id) do update set bookmarked = excluded.bookmarked, note = excluded.note,"
        " updated_at = now() returning updated_at",
        (page_id, person_id, bookmarked, sealed),
    )
    row = await cur.fetchone()
    assert row is not None
    return row[0]


async def my_notes(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, person_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The person's own bookmarks and notes on the case, in page order, unsealed (never logged)."""
    cur = await conn.execute(
        "select n.page_id, p.bundle_page_no, n.bookmarked, n.note, n.updated_at from app.page_notes n"
        " join app.pages p on p.id = n.page_id where p.bundle_id = (select bundle_id from app.cases where id = %s) and "
        "n.person_id = %s"
        " order by p.bundle_page_no",
        (case_id, person_id),
    )
    out = []
    for page_id, page_no, bookmarked, sealed, updated_at in await cur.fetchall():
        note = ""
        if sealed is not None:
            plain = await crypto.decrypt(conn, case_id, bytes(sealed), purpose=note_purpose(page_id, person_id))
            note = plain.decode()
        out.append({"page_no": page_no, "bookmarked": bookmarked, "note": note, "updated_at": updated_at})
    return out


_TO_READ = f"p.bundle_id = (select bundle_id from app.cases where id = %s) and {not_set_aside_sql()}"


async def page_pictures(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[int, str | None]]:
    """(bundle page number, picture path or None) for each page not set aside, in page order."""
    cur = await conn.execute(
        f"select p.bundle_page_no, p.image_path from app.pages p where {_TO_READ} order by p.bundle_page_no",  # noqa: S608
        (case_id,),
    )
    return [(int(r[0]), r[1]) for r in await cur.fetchall()]


async def page_counts(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[int, int]:
    """(pages not set aside, pages set aside): copies, replaced and quarantined pages are set aside."""
    cur = await conn.execute(
        f"select count(*) filter (where {_TO_READ}), count(*) filter (where not ({_TO_READ}))"  # noqa: S608
        " from app.pages p where p.bundle_id = (select bundle_id from app.cases where id = %s)",
        (case_id, case_id, case_id),
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0]), int(row[1])


async def pages_set_aside(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[int, str]]:
    """(bundle page number, reason key) of each page `_TO_READ` leaves out. Held back wins over replaced, and
    replaced over copy, so each page is listed once."""
    cur = await conn.execute(
        "select p.bundle_page_no,"
        " case when p.quarantined then 'reason_held'"
        "      when p.superseded_by_page_id is not null then 'reason_replaced'"
        "      else 'reason_copy' end"
        f" from app.pages p where p.bundle_id = (select bundle_id from app.cases where id = %s) and not ({_TO_READ})"  # noqa: S608
        " order by p.bundle_page_no",
        (case_id, case_id),
    )
    return [(int(r[0]), str(r[1])) for r in await cur.fetchall()]
