"""A case's confirmed focus (decision 0039): the issues the expert confirmed and the words that find them.

Slice C records issues and terms and the expert confirms them as a numbered version (`focus_versions`, append-only);
the reader and the report read what was confirmed through these functions:

- `current_focus_version(conn, case_id)`: the newest confirmed version, or None.
- `has_confirmed_focus(conn, case_id)`: whether the case has one. A case without it keeps reading every page.
- `accepted_terms(conn, case_id, version=None)`: the terms the expert accepted in a version (the current one unless
  named), each with the abbreviations and fact kinds of its pack topic, read from the case's packs (rule 11).
- `focus_issues(conn, case_id, version=None)`: the issues the expert confirmed in a version, in number order.
- `spot_check_outcome(conn, case_id)`: the current version's spot check, as the report states it: done or not,
  how many entries were drawn and how many were marked relevant and not relevant. Not done (nothing drawn) when
  the case has no confirmed version, no sample was drawn, or the sample's table (slice B, `focus_spot_checks`)
  does not exist yet.

They run on the caller's connection under row-level security: someone who cannot see the case's content gets
None, False and []. The words are the case's own, so nothing here is logged.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict

from app.core import packs


class FocusVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    case_id: uuid.UUID
    version: int
    confirmed_by: uuid.UUID
    confirmed_at: datetime


class AcceptedTerm(BaseModel):
    """One accepted term. `topic_key` is None for the expert's own words; `abbreviations` and `fact_kinds` are the
    pack topic's (empty for the expert's own words, and for a topic the pack no longer has)."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    issue_id: uuid.UUID
    term: str
    topic_key: str | None = None
    abbreviations: tuple[str, ...] = ()
    fact_kinds: tuple[str, ...] = ()


class FocusIssue(BaseModel):
    """An issue as confirmed in a version: its number in the instruction letter's order and the letter's words."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    number: int
    text: str


class SpotCheckOutcome(BaseModel):
    """The spot check of the records that did not match the issues, for the current focus version."""

    model_config = ConfigDict(frozen=True)

    done: bool
    drawn: int = 0
    relevant: int = 0
    not_relevant: int = 0


async def current_focus_version(conn: AsyncConnection, case_id: uuid.UUID) -> FocusVersion | None:
    cur = await conn.execute(
        "select id, case_id, version, confirmed_by, created_at from app.focus_versions"
        " where case_id = %s order by version desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return FocusVersion(id=row[0], case_id=row[1], version=row[2], confirmed_by=row[3], confirmed_at=row[4])


async def has_confirmed_focus(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    return await current_focus_version(conn, case_id) is not None


async def accepted_terms(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[AcceptedTerm]:
    """The terms accepted in `version` (default: the current one), in the order the snapshot lists them.

    [] when the case has no such version or the caller cannot see it."""
    if version is None:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case_id,)
        )
    else:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s and version = %s", (case_id, version)
        )
    row = await cur.fetchone()
    if row is None:
        return []
    topics = await _topics_for_case(conn, case_id)
    found: list[AcceptedTerm] = []
    for item in row[0].get("terms", []):
        topic = topics.get(item.get("pack_topic_key") or "", {})
        found.append(
            AcceptedTerm(
                id=item["id"],
                issue_id=item["issue_id"],
                term=item["term"],
                topic_key=item.get("pack_topic_key"),
                abbreviations=tuple(topic.get("abbreviations", ())),
                fact_kinds=tuple(topic.get("fact_kinds", ())),
            )
        )
    return found


async def focus_issues(conn: AsyncConnection, case_id: uuid.UUID, version: int | None = None) -> list[FocusIssue]:
    """The issues confirmed in `version` (default: the current one), in number order.

    [] when the case has no such version or the caller cannot see it."""
    if version is None:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (case_id,)
        )
    else:
        cur = await conn.execute(
            "select snapshot from app.focus_versions where case_id = %s and version = %s", (case_id, version)
        )
    row = await cur.fetchone()
    if row is None:
        return []
    found = [
        FocusIssue(id=item["id"], number=int(item["number"]), text=str(item["text"]))
        for item in row[0].get("issues", [])
    ]
    return sorted(found, key=lambda i: i.number)


async def spot_check_outcome(conn: AsyncConnection, case_id: uuid.UUID) -> SpotCheckOutcome:
    """The current version's spot check: done when a sample was drawn and every item of it is marked.

    Not done when the case has no confirmed version, nothing was drawn, or `app.focus_spot_checks` does not exist
    (it is built in another slice's migration), so a report can be built before that table lands."""
    current = await current_focus_version(conn, case_id)
    if current is None:
        return SpotCheckOutcome(done=False)
    cur = await conn.execute("select to_regclass('app.focus_spot_checks') is not null")
    exists = await cur.fetchone()
    if exists is None or not exists[0]:
        return SpotCheckOutcome(done=False)
    cur = await conn.execute(
        "select count(*)::int, count(*) filter (where marked = 'relevant')::int,"
        " count(*) filter (where marked = 'not_relevant')::int from app.focus_spot_checks"
        " where case_id = %s and focus_version_id = %s",
        (case_id, current.id),
    )
    row = await cur.fetchone()
    drawn, relevant, not_relevant = (row[0], row[1], row[2]) if row is not None else (0, 0, 0)
    return SpotCheckOutcome(
        done=drawn > 0 and relevant + not_relevant == drawn, drawn=drawn, relevant=relevant, not_relevant=not_relevant
    )


async def _topics_for_case(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """The case's pack topics by key; none if the case cannot be seen or its packs are not loaded."""
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    case = await cur.fetchone()
    if case is None:
        return {}
    try:
        pack = packs.default_library().combine(str(case[0]), str(case[1]), str(case[2]))
    except packs.PackError:
        return {}
    return {str(t["key"]): t for t in pack.focus_topics()}
