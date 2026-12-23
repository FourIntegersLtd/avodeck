"""Where the expert has got to on each question (screens 14 and 15).

A question's points are done once a point is kept on one of the two sides and none is still suggested or stale;
it has an opinion once one is saved, and is answered by the rule in `answering`. Only flags and counts leave the
server (rule 6).
"""

from __future__ import annotations

import uuid

from fastapi import Request
from psycopg import AsyncConnection
from pydantic import BaseModel

from app.core.contracts.step_meters import answered_count
from app.core.crypto import CaseCrypto
from app.core.http import DbConn
from app.core.packs import MergedPack
from app.features.write.answering import is_answered, views_for
from app.features.write.common import ANSWERABLE, Crypto, View, case_pack, short_titles
from app.features.write.router import router
from app.features.write.routes_opinion import decrypt_body


class QuestionProgress(BaseModel):
    question_id: uuid.UUID
    number: int
    short_title: str
    points_done: bool
    has_opinion: bool
    answered: bool


class WriteProgress(BaseModel):
    answered: int
    total: int
    questions: list[QuestionProgress]


_SQL = """
select q.id, q.number, coalesce(q.confirmed_text, q.text_verbatim),
  exists (select 1 from app.points p where p.question_id = q.id and p.status = 'accepted' and p.side <> 'neutral')
    and not exists (select 1 from app.points p where p.question_id = q.id and p.status in ('suggested', 'stale')),
  o.body, o.view, q.kind, q.outside_expertise
from app.questions q
left join app.opinions o on o.question_id = q.id
where q.case_id = %s and q.status = any(%s)
order by q.number
"""


async def _rows(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
) -> list[QuestionProgress]:
    cur = await conn.execute(_SQL, (case_id, list(ANSWERABLE)))
    found = await cur.fetchall()
    rows = []
    for (question_id, number, _, points_done, body, view, kind, outside), title in zip(
        found, short_titles([r[2] for r in found]), strict=True
    ):
        words = "" if body is None else await decrypt_body(conn, crypto, case_id, body)
        rows.append(
            QuestionProgress(
                question_id=question_id,
                number=number,
                short_title=title,
                points_done=points_done,
                has_opinion=body is not None,
                answered=is_answered(words, view, views_for(pack, kind, outside=outside)),
            )
        )
    return rows


@answered_count.register
async def count_answered(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
) -> tuple[int, int]:
    """(answered, to answer): the step bar's count, the same as the write screen's."""
    rows = await _rows(conn, crypto, case_id, pack)
    return sum(r.answered for r in rows), len(rows)


@router.get("/cases/{case_id}/write-progress", response_model=WriteProgress)
async def write_progress(
    case_id: uuid.UUID, request: Request, access: View, conn: DbConn, crypto: Crypto
) -> WriteProgress:
    """Per answerable question: are its points settled, is there an opinion, is it answered; and the count."""
    rows = await _rows(conn, crypto, case_id, await case_pack(request, conn, case_id))
    return WriteProgress(answered=sum(r.answered for r in rows), total=len(rows), questions=rows)
