"""Slice E's Today items (screen 03, `core/contracts/today.py`): keys and counts only (rule 6).

- `write_questions_without_opinion`: per case where the person is the named expert, the confirmed
  questions not yet answered, by the rule in `answering` (N-041). Opens screen 15.
- `write_points_not_considered`: per case where the person is the named expert, the points still
  suggested or gone stale, waiting for the expert to accept or remove them. Opens screen 14.
Only the named expert writes (`opinion.write`), so no one else sees them.
"""

from __future__ import annotations

import uuid
from collections import Counter

from psycopg import AsyncConnection

from app.core.contracts.today import CaseCard, NeedsYouItem, needs_you
from app.core.packs import default_library
from app.features.write.answering import is_answered_as, views_for
from app.features.write.common import ANSWERABLE

_QUESTIONS = """
select q.case_id, q.kind, q.outside_expertise, o.id is not null, coalesce(o.has_words, true), o.view
from app.questions q
join app.cases c on c.id = q.case_id
left join app.opinions o on o.question_id = q.id
where q.case_id = any(%s) and c.named_expert_id = app.current_person_id() and q.status = any(%s)
"""

_NOT_CONSIDERED = """
select p.case_id, count(*)::int
from app.points p
join app.cases c on c.id = p.case_id
where p.case_id = any(%s) and c.named_expert_id = app.current_person_id() and p.status in ('suggested', 'stale')
group by p.case_id
"""


def _item(case_id: uuid.UUID, kind: str, what: str, screen: str, rank: int, count: int) -> NeedsYouItem:
    return NeedsYouItem(
        kind=kind,
        case_id=case_id,
        rank=rank,
        label_key=f"write.today.{what}",
        action_key=f"write.today.{what}_action",
        screen=screen,
        count=count,
    )


@needs_you.provider("write_questions_without_opinion")
async def questions_without_opinion(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
    packs = {c.case_id: (c.jurisdiction, c.case_type, c.specialty) for c in cards}
    cur = await conn.execute(_QUESTIONS, (list(packs), list(ANSWERABLE)))
    unanswered: Counter[uuid.UUID] = Counter()
    for case_id, kind, outside, saved, words, view in await cur.fetchall():
        views = views_for(default_library().combine(*packs[case_id]), kind, outside=outside)
        if not is_answered_as(saved and words, view, views):
            unanswered[case_id] += 1
    what = "questions_without_opinion"
    return [_item(case_id, f"write_{what}", what, "S15", 60, count) for case_id, count in unanswered.items()]


@needs_you.provider("write_points_not_considered")
async def points_not_considered(conn: AsyncConnection, cards: list[CaseCard]) -> list[NeedsYouItem]:
    args = ([c.case_id for c in cards],)
    kind = "write_points_not_considered"
    cur = await conn.execute(_NOT_CONSIDERED, args)
    return [_item(case_id, kind, "points_not_considered", "S14", 55, count) for case_id, count in await cur.fetchall()]
