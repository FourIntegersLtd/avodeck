"""Flag `verify_at_cite` (decision 0039): findings the expert has not checked yet, offered for citing.

With the flag on the workspace also lists findings still only suggested, on pages the named expert has read
and the person asking has read (the blind-read rule, and the read log fails closed), each marked
`needs_check`. Rejected, checked, set-aside and "Please check" facts are never offered. Offering a finding
changes nothing about citing: the server still refuses a citation of a fact that is not verified or edited
(`not_citable`); the web checks the finding through the reader's own route first.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import Request
from pydantic import BaseModel

from app.core import flags
from app.core.contracts.fact_flags import RECHECK
from app.core.contracts.fact_values import open_value, sealing_ready, value_columns
from app.core.contracts.reading import PageReadLog
from app.core.contracts.set_aside import not_set_aside_sql
from app.core.http import DbConn
from app.features.write.common import _crypto

FLAG = "verify_at_cite"
# A page-ordered list the screen shows in a folded section; no bundle has more suggestions than this to cite from.
MOST_OFFERED = 300


class SuggestedFact(BaseModel):
    fact_id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    kind: str
    value: str
    event_date: date | None
    word_ids: list[str]
    fact_version: int
    needs_check: bool = True


async def suggested_facts(request: Request, conn: DbConn, case_id: uuid.UUID) -> list[SuggestedFact]:
    """The findings to offer, or none when the flag is off or no read log is wired."""
    reads: PageReadLog | None = getattr(request.app.state, "page_reads", None)
    if reads is None or not await flags.is_enabled(conn, FLAG):
        return []
    cur = await conn.execute(
        "select named_expert_id, nullif(current_setting('app.person_id', true), '')::uuid from app.cases where id = %s",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None or row[1] is None:
        return []
    named, person = row
    # Read for citing (the named expert's reads only), and in the picture the page's words came from now (rule 3).
    read = await reads.read_page_ids(conn, case_id, named) & await reads.own_read_page_ids(conn, case_id, named)
    if not read:
        return []
    has_value = "f.value is not null"
    if await sealing_ready(conn):
        has_value = "(f.value is not null or f.value_sealed is not null)"
    cur = await conn.execute(
        f"select f.id, f.page_id, p.bundle_page_no, f.kind, {await value_columns(conn)}, f.event_date, f.word_ids,"  # noqa: S608
        " f.version from app.facts f join app.pages p on p.id = f.page_id"
        " where f.case_id = %s and f.status = 'suggested' and "
        + has_value
        + " and f.page_id = any(%s) and "
        + not_set_aside_sql("p")
        + " and not exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = %s)"
        " order by p.bundle_page_no, f.created_at, f.id limit %s",
        (case_id, list(read), RECHECK, MOST_OFFERED),
    )
    rows = await cur.fetchall()
    offered = [
        SuggestedFact(
            fact_id=r[0],
            page_id=r[1],
            page_no=r[2],
            kind=r[3],
            value=str(await open_value(conn, lambda: _crypto(request), case_id, r[0], r[4], r[5])),
            event_date=r[6],
            word_ids=r[7],
            fact_version=r[8],
        )
        for r in rows
    ]
    if person == named:
        return offered
    # Anyone else sees a suggestion only on a page they have read themselves (rule 3).
    # One read of the case's read log (core contract), filtered here: not one query per offered page.
    own = await reads.own_read_page_ids(conn, case_id, person)
    return [s for s in offered if s.page_id in own]
