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
from tests.support.focus import add_focus_version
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
    snapshot = {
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
