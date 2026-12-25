"""The user's choice of focused review (decision 0039, amended), beneath the staff flag `focus_filter`.

- `GET/PUT /v1/me/focus-default`: the person's own account default for their NEW cases (S28): each case keeps the one
  it was made with (migration 0092), so the PUT changes no case that exists. Shown only while the flag is on for them
  (`available`); the PUT answers 404 while it is off. No step-up: not sign, send, export, delete or a retention
  change.
- `GET /v1/cases/{case_id}/focus-choice`: what the screens show and the slices read (`app.core.contracts.focus`):
  whether the flag is on for the case's named expert, the choice saved on the case, the expert's account default (for
  new cases only) and the resolved answer. `case.view_content`; anyone else gets 404 (rule 9). The case's choice is
  recorded by slice C's route through `focus.set_case_choice`; the server sends the resolved boolean, the browser
  decides nothing.
All through row-level security as the signed-in person. Nothing here deletes anything.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import Depends
from pydantic import BaseModel, StrictBool

from app.core import flags
from app.core.auth.access import require_case_access
from app.core.contracts import focus
from app.core.http import DbConn, router

focus_router = router(prefix="/v1", tags=["focus"])


class FocusDefault(BaseModel):
    available: bool
    enabled: bool


class FocusDefaultIn(BaseModel):
    enabled: StrictBool


class FocusChoice(BaseModel):
    available: bool
    case_choice: bool | None
    account_default: bool
    on: bool
    set_by: uuid.UUID | None
    set_at: datetime | None


async def _default(conn: DbConn) -> FocusDefault:
    cur = await conn.execute("select focus_review_default from app.people where id = app.current_person_id()")
    row = await cur.fetchone()
    return FocusDefault(available=await flags.is_enabled(conn, focus.FOCUS_FLAG), enabled=bool(row and row[0]))


@focus_router.get("/me/focus-default", response_model=FocusDefault)
async def get_focus_default(conn: DbConn) -> FocusDefault:
    return await _default(conn)


@focus_router.put(
    "/me/focus-default", response_model=FocusDefault, dependencies=[Depends(flags.require_flag(focus.FOCUS_FLAG))]
)
async def put_focus_default(body: FocusDefaultIn, conn: DbConn) -> FocusDefault:
    await conn.execute(
        "update app.people set focus_review_default = %s where id = app.current_person_id()", (body.enabled,)
    )
    return await _default(conn)


@focus_router.get("/cases/{case_id}/focus-choice", response_model=FocusChoice)
async def get_focus_choice(
    case_id: uuid.UUID,
    _access: Annotated[object, Depends(require_case_access("case.view_content"))],
    conn: DbConn,
) -> FocusChoice:
    found = await focus.case_focus(conn, case_id)
    return FocusChoice(
        available=found.flag_on,
        case_choice=found.case_choice,
        account_default=found.account_default,
        on=found.on,
        set_by=found.set_by,
        set_at=found.set_at,
    )
