"""Slice G's Today items (screen 03). Only the named expert answers questions, reads for the report and
confirms claims, so only they see these. Keys and counts only (rule 6)."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard, NeedsYouItem, needs_you
from app.features.after_serving import events
from app.features.after_serving.common import due_at, fetch_all

# The cases on the list where the signed-in person is the named expert; takes the list of ids.
_MINE = "(select id from app.cases where id = any(%s) and named_expert_id = app.current_person_id())"


def _ids(cards: list[CaseCard]) -> list[uuid.UUID]:
    return [c.case_id for c in cards]


@needs_you.provider("after_serving_written_questions_due")
async def written_questions_due(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
    if not cards:
        return []
    rows = await fetch_all(
        conn,
        "select r.case_id, r.id, count(q.id) as n, d.due_on, d.timezone from app.written_question_rounds r"
        " join app.written_questions q on q.round_id = r.id and q.status in ('received', 'answering')"
        " left join app.deadlines d on d.id = r.deadline_id"
        f" where r.case_id in {_MINE} and r.status = 'open' group by r.case_id, r.id, d.due_on, d.timezone"
        " order by d.due_on nulls last",
        (_ids(cards),),
    )
    return [
        NeedsYouItem(
            kind="after_serving_written_questions_due",
            case_id=r["case_id"],
            rank=20,
            due_at=due_at(r["due_on"], r["timezone"]) if r["due_on"] else None,
            label_key="after_serving.today.questions_due",
            action_key="after_serving.today.answer_questions",
            screen="S20",
            count=int(r["n"]),
        )
        for r in rows
    ]


@needs_you.provider("after_serving_new_pages")
async def new_pages(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
    if not cards:
        return []
    rows = await fetch_all(
        conn,
        # The serving is looked up once for each case (materialized), and pages only for the cases that have one.
        "with served as materialized (select id, bundle_id, app.after_serving_served_at(id) as served_at"
        f" from app.cases where id in {_MINE})"
        " select s.id as case_id, app.current_person_id() as me, n.pages from served s"
        " cross join lateral (select array_agg(p.id) as pages from app.pages p where p.bundle_id = s.bundle_id"
        " and p.created_at > s.served_at and p.bundle_page_no is not null) n"
        " where s.served_at is not null and n.pages is not null order by s.id",
        (_ids(cards),),
    )
    app = events.current_app()
    reads: Any = getattr(app.state, "page_reads", None) if app is not None else None
    out: list[NeedsYouItem] = []
    for r in rows:
        read = set(await reads.read_page_ids(conn, r["case_id"], r["me"])) if reads is not None else set()
        unread = [p for p in r["pages"] if p not in read]
        if unread:
            out.append(
                NeedsYouItem(
                    kind="after_serving_new_pages",
                    case_id=r["case_id"],
                    rank=30,
                    label_key="after_serving.today.new_pages",
                    action_key="after_serving.today.read_new_pages",
                    screen="S21",
                    count=len(unread),
                )
            )
    return out


@needs_you.provider("after_serving_opposing_to_check")
async def opposing_to_check(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
    if not cards:
        return []
    rows = await fetch_all(
        conn,
        f"select case_id, count(*) as n from app.opposing_claims where case_id in {_MINE} and status <> 'unchecked'"
        " and not expert_confirmed group by case_id",
        (_ids(cards),),
    )
    return [
        NeedsYouItem(
            kind="after_serving_opposing_to_check",
            case_id=r["case_id"],
            rank=40,
            label_key="after_serving.today.opposing_to_check",
            action_key="after_serving.today.check_opposing",
            screen="S21",
            count=int(r["n"]),
        )
        for r in rows
    ]
