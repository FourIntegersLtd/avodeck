"""Arrange a confirmed focus and a spot-check sample for slice F's tests (decision 0039, flag `focus_filter`).

The sample's table (`app.focus_spot_checks`, migration 0231) is built in another slice's pull request, so this
helper tolerates it being absent: until it exists it makes a minimal stand-in with the columns the data
dictionary names, and `remove_stand_in` drops that again. Once the real table exists, rows go into it as they are.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import psycopg

from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version

STAND_IN = (
    "create table app.focus_spot_checks (id uuid primary key default gen_random_uuid(), case_id uuid not null,"
    " focus_version_id uuid not null, entry_id uuid not null default gen_random_uuid(), seed integer not null"
    " default 1, marked text, marked_by uuid, marked_at timestamptz)"
)


def table_exists(admin: psycopg.Connection) -> bool:
    row = admin.execute("select to_regclass('app.focus_spot_checks')").fetchone()
    return row is not None and row[0] is not None


def make_stand_in(admin: psycopg.Connection) -> bool:
    """Create the stand-in table when the real one is not there; True when this call made it."""
    if table_exists(admin):
        return False
    admin.execute(STAND_IN)
    admin.execute("grant select on app.focus_spot_checks to app_api, app_worker")
    return True


def remove_stand_in(admin: psycopg.Connection, made: bool) -> None:
    if made:
        admin.execute("drop table if exists app.focus_spot_checks")


def confirm_focus(
    admin: psycopg.Connection, case: uuid.UUID, expert: uuid.UUID, *, words: Sequence[str] = ("ferritin", "Hb")
) -> uuid.UUID:
    """One confirmed issue with its words, as version 1; returns the version's id."""
    issue = add_focus_issue(admin, case, number=1, text="Whether the result was acted on", status="confirmed")
    terms = [(add_focus_term(admin, case, issue, word, origin="expert", topic=None), word) for word in words]
    snapshot = {
        "issues": [{"id": str(issue), "number": 1, "text": "Whether the result was acted on"}],
        "terms": [{"id": str(t), "issue_id": str(issue), "term": word, "pack_topic_key": None} for t, word in terms],
    }
    return add_focus_version(admin, case, 1, expert, snapshot)


def draw_sample(
    admin: psycopg.Connection, case: uuid.UUID, version: uuid.UUID, expert: uuid.UUID, marks: Sequence[str | None]
) -> None:
    """A sample of the not-matched pile with each item's mark (`relevant`, `not_relevant` or None); the table must
    exist (`make_stand_in` first)."""
    for mark in marks:
        admin.execute(
            "insert into app.focus_spot_checks (case_id, focus_version_id, marked, marked_by, marked_at)"
            " values (%s, %s, %s, %s, case when %s::text is null then null else now() end)",
            (case, version, mark, expert if mark else None, mark),
        )
