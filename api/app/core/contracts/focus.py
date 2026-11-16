"""A case's confirmed focus (decision 0039): the issues the expert confirmed and the words that find them.

Slice C records issues and terms and the expert confirms them as a numbered version (`focus_versions`, append-only);
the reader and the report read what was confirmed through these three functions:

- `current_focus_version(conn, case_id)`: the newest confirmed version, or None.
- `has_confirmed_focus(conn, case_id)`: whether the case has one. A case without it keeps reading every page.
- `accepted_terms(conn, case_id, version=None)`: the terms the expert accepted in a version (the current one unless
  named), each with the abbreviations and fact kinds of its pack topic, read from the case's packs (rule 11).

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
from app.core.jobs import JobRegistry, registry

SCORE_FOCUS = "score_focus"


async def queue_focus_scoring(
    conn: AsyncConnection, case_id: uuid.UUID, jobs: JobRegistry = registry
) -> uuid.UUID | None:
    """Queue the scoring of the case's newest confirmed focus, on the caller's connection (the request's transaction).

    Slice C calls this when the expert confirms the issues; it cannot import the pipeline slice, which owns and
    registers the `score_focus` kind. Returns the job id, or None when no slice has registered that kind."""
    if SCORE_FOCUS not in jobs.kinds:
        return None
    return await jobs.enqueue(conn, case_id, SCORE_FOCUS)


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
