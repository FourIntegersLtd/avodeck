"""Arrange rows in the focus tables (migrations 0077-0079) as the local admin role. Values are made up and short."""

from __future__ import annotations

import json
import uuid

import psycopg

ISSUE_PATH = {"suggested": [], "confirmed": ["confirmed"], "edited": ["edited"], "removed": ["removed"]}
TERM_PATH = {"suggested": [], "accepted": ["accepted"], "removed": ["removed"]}


def add_focus_issue(
    admin: psycopg.Connection,
    case: uuid.UUID,
    *,
    number: int = 1,
    status: str = "suggested",
    origin: str = "letter",
    text: str = "Whether the dependence was addressed",
) -> uuid.UUID:
    """A focus issue, reaching `status` through the documented path (an expert's own issue starts confirmed)."""
    iid = uuid.uuid4()
    start = "confirmed" if origin == "expert" else "suggested"
    admin.execute(
        "insert into app.focus_issues (id, case_id, number, text_verbatim, source_word_ids, origin, status)"
        " values (%s, %s, %s, %s, %s, %s, %s)",
        (iid, case, number, text, [] if origin == "expert" else ["w1"], origin, start),
    )
    if status != start:
        for step in ISSUE_PATH[status]:
            admin.execute("update app.focus_issues set status = %s where id = %s", (step, iid))
    return iid


def add_focus_term(
    admin: psycopg.Connection,
    case: uuid.UUID,
    issue: uuid.UUID,
    term: str,
    *,
    status: str = "accepted",
    origin: str = "pack",
    topic: str | None = "zz_topic",
) -> uuid.UUID:
    """A focus term, reaching `status` through the documented path (an expert's own term starts accepted)."""
    tid = uuid.uuid4()
    start = "accepted" if origin == "expert" else "suggested"
    admin.execute(
        "insert into app.focus_terms (id, case_id, issue_id, term, origin, pack_topic_key, status)"
        " values (%s, %s, %s, %s, %s, %s, %s)",
        (tid, case, issue, term, origin, topic if origin == "pack" else None, start),
    )
    if status != start:
        for step in TERM_PATH[status]:
            admin.execute("update app.focus_terms set status = %s where id = %s", (step, tid))
    return tid


def add_focus_version(
    admin: psycopg.Connection, case: uuid.UUID, version: int, by: uuid.UUID, snapshot: dict[str, object] | None = None
) -> uuid.UUID:
    vid = uuid.uuid4()
    admin.execute(
        "insert into app.focus_versions (id, case_id, version, snapshot, confirmed_by) values (%s, %s, %s, %s, %s)",
        (vid, case, version, json.dumps(snapshot or {"issues": [], "terms": []}), by),
    )
    return vid
