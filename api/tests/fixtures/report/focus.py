"""Arrange a confirmed focus and a spot-check draw for slice F's tests (decision 0039, flag `focus_filter`).

Rows go into the real tables: `focus_spot_checks` (migration 0231) holds ONE row for each (case, focus version), with
the entries drawn from the not-matched pile and the expert's answer for each.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import psycopg

from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version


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
    admin: psycopg.Connection,
    case: uuid.UUID,
    version: uuid.UUID,
    expert: uuid.UUID,
    marks: Sequence[str | None],
    *,
    entries: Sequence[uuid.UUID] | None = None,
) -> None:
    """The draw for a version: one entry for each mark (`relevant`, `not_relevant` or None for not yet answered).

    `marks=[]` is the draw of an empty not-matched pile (no entries, answered at once, F134). Pass `entries` to draw
    real entries (as many as there are marks); otherwise the ids are not tied to any entry."""
    ids = list(entries) if entries is not None else [uuid.uuid4() for _ in marks]
    assert len(ids) == len(marks)
    answers = {str(i): m for i, m in zip(ids, marks, strict=True) if m}
    admin.execute(
        "insert into app.focus_spot_checks"
        " (case_id, focus_version_id, seed, entry_ids, answers, created_by, answered_at)"
        " values (%s, %s, 1, %s, %s, %s, case when %s then now() end)",
        (case, version, ids, json.dumps(answers), expert, len(answers) == len(ids)),
    )


def score_none_pile(
    admin: psycopg.Connection, case: uuid.UUID, version: uuid.UUID, page: uuid.UUID, count: int
) -> list[uuid.UUID]:
    """`count` entries on `page`, all scored into the not-matched pile for `version`; returns their ids."""
    found = [add_entry(admin, case, page, n) for n in range(1, count + 1)]
    for entry in found:
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, 'none', 0, '[]'::jsonb)",
            (entry, case, version),
        )
    return found
