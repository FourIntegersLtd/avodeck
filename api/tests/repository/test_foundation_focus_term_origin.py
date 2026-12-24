"""`AcceptedTerm.origin` (core/contracts/focus.py): where an accepted word came from, as stored on `focus_terms.origin`
(`pack`, `ai` or `expert`) and written into the version's snapshot by the setup slice. A version confirmed before the
snapshot carried an origin gives None. Setup writes the origin; the report reads it to say when the AI suggested a word.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.focus import accepted_terms
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def term(word: str, issue: uuid.UUID, origin: str | None = None) -> dict[str, object]:
    found: dict[str, object] = {"id": str(uuid.uuid4()), "issue_id": str(issue), "term": word, "pack_topic_key": None}
    if origin is not None:
        found["origin"] = origin
    return found


async def test_each_accepted_term_carries_its_origin_and_older_snapshots_give_none(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    issue = uuid.uuid4()
    snapshot: dict[str, object] = {
        "issues": [{"id": str(issue), "number": 1, "text": "An issue"}],
        "terms": [
            term("one", issue, "pack"),
            term("two", issue, "ai"),
            term("three", issue, "expert"),
            term("old", issue),
        ],
    }
    add_focus_version(admin, case, 1, expert, snapshot)
    async with api_db.request(scope_for(expert)) as conn:
        found = await accepted_terms(conn, case)
    assert [(t.term, t.origin) for t in found] == [("one", "pack"), ("two", "ai"), ("three", "expert"), ("old", None)]


async def test_a_snapshot_without_origin_takes_the_origin_of_its_term_row(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    issue = add_focus_issue(admin, case)
    suggested = add_focus_term(admin, case, issue, "found by the AI", origin="ai")
    own = add_focus_term(admin, case, issue, "the expert's own", origin="expert")
    stated = add_focus_term(admin, case, issue, "stated in the snapshot", origin="ai")
    snapshot = {
        "issues": [{"id": str(issue), "number": 1, "text": "An issue"}],
        "terms": [
            {"id": str(suggested), "issue_id": str(issue), "term": "found by the AI", "pack_topic_key": None},
            {"id": str(own), "issue_id": str(issue), "term": "the expert's own", "pack_topic_key": None},
            {
                "id": str(stated),
                "issue_id": str(issue),
                "term": "stated in the snapshot",
                "pack_topic_key": None,
                "origin": "expert",  # the snapshot's own origin always wins
            },
        ],
    }
    add_focus_version(admin, case, 1, expert, snapshot)
    async with api_db.request(scope_for(expert)) as conn:
        found = await accepted_terms(conn, case)
    assert [(t.term, t.origin) for t in found] == [
        ("found by the AI", "ai"),
        ("the expert's own", "expert"),
        ("stated in the snapshot", "expert"),
    ]


async def test_a_snapshot_term_whose_row_is_gone_gives_none(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    issue = add_focus_issue(admin, case)
    gone = term("gone", issue)
    add_focus_term(admin, case, issue, "other word", origin="ai")  # a row exists, but not for this id
    add_focus_version(admin, case, 1, expert, {"issues": [], "terms": [gone]})
    async with api_db.request(scope_for(expert)) as conn:
        found = await accepted_terms(conn, case)
    assert [(t.term, t.origin) for t in found] == [("gone", None)]


async def test_each_accepted_term_says_whether_the_expert_typed_or_ticked_it(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    """FR-03: the report may say the expert chose a word only when the version recorded that they did."""
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    issue = uuid.uuid4()
    terms = [
        {**term("one", issue, "expert"), "chosen": "typed"},
        {**term("two", issue, "ai"), "chosen": "ticked"},
        term("before the fix", issue, "pack"),
    ]
    add_focus_version(admin, case, 1, expert, {"issues": [], "terms": terms})
    async with api_db.request(scope_for(expert)) as conn:
        found = await accepted_terms(conn, case)
    assert [(t.term, t.chosen) for t in found] == [("one", "typed"), ("two", "ticked"), ("before the fix", None)]
