"""SQL for the page-review tables (0244) and the lookups their routes need. Ids and codes only (rule 6)."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.focus import current_focus_version
from app.core.contracts.page_states import PageState
from app.core.contracts.set_aside import not_set_aside_sql


async def _one(conn: AsyncConnection, sql: str, args: tuple[Any, ...]) -> tuple[Any, ...] | None:
    cur = await conn.execute(sql, args)
    return await cur.fetchone()


async def page(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> tuple[uuid.UUID, str | None] | None:
    """The page's id and stored picture."""
    row = await _one(
        conn,
        "select id, image_path from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s",
        (case_id, page_no),
    )
    return None if row is None else (row[0], row[1])


async def open_facts(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> list[tuple[Any, ...]]:
    cur = await conn.execute(
        "select id, needs_resolution, field_word_ids, conflict_word_ids from app.facts"
        " where case_id = %s and page_id = %s and withdrawn_reason is null and status <> 'rejected'"
        " and needs_resolution && '{incomplete,conflict,possible_duplicate}' order by created_at, id",
        (case_id, page_id),
    )
    return await cur.fetchall()


async def open_pairs(conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """The other fact of each unresolved possible-duplicate pair, with its page number."""
    cur = await conn.execute(
        "select distinct f.id, p.bundle_page_no from app.fact_possible_duplicates d"
        " join app.facts f on f.id = case when d.fact_id = %(fact)s then d.other_fact_id else d.fact_id end"
        " join app.pages p on p.id = f.page_id"
        " where d.case_id = %(case)s and d.resolved_at is null and %(fact)s in (d.fact_id, d.other_fact_id)"
        " order by p.bundle_page_no, f.id",
        {"case": case_id, "fact": fact_id},
    )
    return [(i, int(n)) for i, n in await cur.fetchall()]


async def close_pair(conn: AsyncConnection, case_id: uuid.UUID, one: uuid.UUID, other: uuid.UUID) -> None:
    await conn.execute(
        "update app.fact_possible_duplicates set resolved_at = now() where case_id = %s and resolved_at is null"
        " and ((fact_id = %s and other_fact_id = %s) or (fact_id = %s and other_fact_id = %s))",
        (case_id, one, other, other, one),
    )


async def answered(conn: AsyncConnection, case_id: uuid.UUID, fact_id: uuid.UUID) -> dict[str, tuple[str, list[str]]]:
    """The conflicting fields already answered for the fact as the system now has it: field to (choice, word ids)."""
    cur = await conn.execute(
        "select r.field, r.choice, r.word_ids from app.fact_resolutions r join app.facts f on f.id = r.fact_id"
        " where r.case_id = %s and r.fact_id = %s and r.item = 'conflict' and r.result_version = f.result_version"
        " order by r.at",  # a field asked again: the latest answer counts
        (case_id, fact_id),
    )
    return {f: (c, w) for f, c, w in await cur.fetchall()}


async def result_version(conn: AsyncConnection, fact_id: uuid.UUID) -> int | None:
    row = await _one(conn, "select result_version from app.facts where id = %s", (fact_id,))
    return None if row is None else int(row[0])


async def unsorted_pages(
    conn: AsyncConnection, case_id: uuid.UUID, pages: list[PageState], complete: bool
) -> list[int] | None:
    """The pages not sorted yet, in page order: still waiting to be processed, or with an entry the current focus has
    not scored, whatever a further sort is doing meanwhile. A page that could not be processed, with nothing left to
    score, does not wait. Pages set aside are not to be read, so they are left out. None while the case has no
    confirmed focus: nothing is sorted then."""
    focus = await current_focus_version(conn, case_id)
    if focus is None:
        return None
    cur = await conn.execute(
        "select p.bundle_page_no, coalesce(bool_or(e.id is not null and s.entry_id is null), false),"  # noqa: S608
        " bool_or(e.id is not null) from app.pages p"
        " left join app.record_entries e on e.page_id = p.id"
        " left join app.entry_focus_scores s on s.entry_id = e.id and s.focus_version_id = %s and s.case_id = %s"
        f" where p.bundle_id = (select bundle_id from app.cases where id = %s) and {not_set_aside_sql('p')}"
        " group by p.bundle_page_no",
        (focus.id, case_id, case_id),
    )
    entries = {int(n): (bool(unscored), bool(found)) for n, unscored, found in await cur.fetchall()}
    out = []
    for page in pages:
        if page.page_no not in entries:
            continue
        unscored, found = entries[page.page_no]
        waiting = page.state in ("cut", "words_available") or unscored
        # Its entries may not be made yet while the bundle is still being processed.
        if waiting or (page.state == "extracted" and not found and not complete):
            out.append(page.page_no)
    return out


async def hold_page_to_look(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """Keeps the page's picture from being replaced until this transaction ends (0245)."""
    await conn.execute("select app.hold_page_to_look(%s)", (page_id,))


async def add_acknowledgement(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    revision: int,
    facts: list[tuple[uuid.UUID, int]],
    result_hash: str,
) -> None:
    await conn.execute(
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids, fact_versions,"
        " result_hash) values (%s, %s, %s, %s, %s, %s, %s)",
        (case_id, page_id, person_id, revision, [i for i, _ in facts], [v for _, v in facts], result_hash),
    )


async def add_resolution(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    person_id: uuid.UUID,
    revision: int,
    fact_id: uuid.UUID,
    item: str,
    field: str | None,
    choice: str,
    word_ids: list[str],
) -> None:
    await conn.execute(
        "insert into app.fact_resolutions (case_id, page_id, person_id, revision, fact_id, result_version, item,"
        " field, choice, word_ids) select %s, page_id, %s, %s, id, result_version, %s, %s, %s, %s"
        " from app.facts where id = %s",
        (case_id, person_id, revision, item, field, choice, word_ids, fact_id),
    )


async def region(conn: AsyncConnection, page_id: uuid.UUID, region_id: uuid.UUID) -> bool | None:
    """Whether the page's region is still live; None when the page has no such region."""
    row = await _one(
        conn,
        "select superseded_at is null from app.page_regions where id = %s and page_id = %s",
        (region_id, page_id),
    )
    return None if row is None else bool(row[0])


async def last_disposition(conn: AsyncConnection, case_id: uuid.UUID, region_id: uuid.UUID) -> str | None:
    row = await _one(
        conn,
        "select disposition from app.region_dispositions where case_id = %s and region_id = %s"
        " order by at desc, id limit 1",
        (case_id, region_id),
    )
    return None if row is None else str(row[0])


async def add_disposition(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    revision: int,
    region_id: uuid.UUID,
    disposition: str,
) -> None:
    await conn.execute(
        "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
        " values (%s, %s, %s, %s, %s, %s)",
        (case_id, page_id, person_id, revision, region_id, disposition),
    )


async def add_own_eyes(
    conn: AsyncConnection,
    check_id: uuid.UUID,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    person_id: uuid.UUID,
    revision: int,
    image_sha256: str,
    region_id: uuid.UUID | None,
    outcome: str,
    fact_ids: list[uuid.UUID],
    region_ids: list[uuid.UUID],
    limitation_sealed: bytes | None,
) -> None:
    await conn.execute(
        "insert into app.own_eyes_checks (id, case_id, page_id, person_id, revision, image_sha256, region_id, outcome,"
        " fact_ids, region_ids, limitation_sealed) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            check_id,
            case_id,
            page_id,
            person_id,
            revision,
            image_sha256,
            region_id,
            outcome,
            fact_ids,
            region_ids,
            limitation_sealed,
        ),
    )


async def reading_numbers(
    conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID
) -> tuple[int, str | None, set[int]]:
    """Pages with facts, the case's processing state, and the pages this person checked by their own eyes."""
    facts = await _one(
        conn,
        "select count(distinct page_id) from app.facts where case_id = %s and withdrawn_reason is null"
        " and status <> 'rejected'",
        (case_id,),
    )
    state = await _one(conn, "select processing_state from app.cases where id = %s", (case_id,))
    cur = await conn.execute(
        "select distinct p.bundle_page_no from app.own_eyes_checks o join app.pages p on p.id = o.page_id"
        " where o.case_id = %s and o.person_id = %s and o.region_id is null",
        (case_id, person_id),
    )
    return (
        int(facts[0]) if facts else 0,
        None if state is None else state[0],
        {int(r[0]) for r in await cur.fetchall()},
    )


async def in_page(
    conn: AsyncConnection, page_id: uuid.UUID, case_id: uuid.UUID, facts: list[uuid.UUID], regions: list[uuid.UUID]
) -> bool:
    """Whether every fact and region named belongs to the page."""
    row = await _one(
        conn,
        "select (select count(*) from app.facts where id = any(%s) and page_id = %s and case_id = %s),"
        " (select count(*) from app.page_regions where id = any(%s) and page_id = %s)",
        (facts, page_id, case_id, regions, page_id),
    )
    return row is not None and (int(row[0]), int(row[1])) == (len(set(facts)), len(set(regions)))
