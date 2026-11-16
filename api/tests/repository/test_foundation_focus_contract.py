"""`core/contracts/focus.py`: what other slices read about a case's confirmed focus (decision 0039).

- `current_focus_version(conn, case_id)`: the newest confirmed version, or None.
- `has_confirmed_focus(conn, case_id)`: the case has one (a case without it keeps reading every page).
- `accepted_terms(conn, case_id, version=None)`: the terms the expert accepted in a version (default the current
  one), each with its topic's abbreviations and fact kinds read from the case's pack.
Runs on the caller's connection, so row-level security applies. Expected words come from the fixture pack file.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from app.core.contracts.focus import accepted_terms, current_focus_version, has_confirmed_focus

from app.core.db import Database
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

TOPIC = FIXTURE.raw("specialty", "focus_topics.yaml")["topics"][0]


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    p = {n: seed.person() for n in ("expert", "viewer", "outsider")}
    org = seed.org(kind="team", members={p["expert"]: "owner"})
    seed.org(kind="personal", members={p["outsider"]: "owner"})
    p["case"] = seed.case(org, p["expert"], members={p["viewer"]: "viewer"})
    return p


def snapshot(*terms: dict[str, object]) -> dict[str, object]:
    return {"issues": [{"id": str(uuid.uuid4()), "number": 1, "text": "An issue"}], "terms": list(terms)}


def pack_term(term: str, issue: uuid.UUID) -> dict[str, object]:
    return {"id": str(uuid.uuid4()), "issue_id": str(issue), "term": term, "pack_topic_key": TOPIC["key"]}


def own_term(term: str, issue: uuid.UUID) -> dict[str, object]:
    return {"id": str(uuid.uuid4()), "issue_id": str(issue), "term": term, "pack_topic_key": None}


async def test_a_case_with_no_confirmed_focus_has_none(api_db: Database, world: dict[str, uuid.UUID]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await current_focus_version(conn, world["case"]) is None
        assert await has_confirmed_focus(conn, world["case"]) is False
        assert await accepted_terms(conn, world["case"]) == []


async def test_the_current_version_is_the_newest(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"])
    add_focus_version(admin, world["case"], 2, world["expert"])
    async with api_db.request(scope_for(world["viewer"])) as conn:
        current = await current_focus_version(conn, world["case"])
        assert current is not None
        assert (current.version, current.confirmed_by) == (2, world["expert"])
        assert current.confirmed_at is not None
        assert await has_confirmed_focus(conn, world["case"]) is True


async def test_accepted_terms_carry_the_topics_words_and_fact_kinds_from_the_pack(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    issue = uuid.uuid4()
    first, second = pack_term(str(TOPIC["terms"][0]), issue), own_term("my own word", issue)
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(first, second))
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await accepted_terms(conn, world["case"])
    assert [(t.id, t.term, t.issue_id, t.topic_key) for t in found] == [
        (uuid.UUID(str(first["id"])), TOPIC["terms"][0], issue, TOPIC["key"]),
        (uuid.UUID(str(second["id"])), "my own word", issue, None),
    ]
    assert list(found[0].abbreviations) == TOPIC.get("abbreviations", [])
    assert list(found[0].fact_kinds) == TOPIC.get("fact_kinds", [])
    assert found[1].abbreviations == () and found[1].fact_kinds == ()


async def test_an_older_version_keeps_its_own_terms(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    issue = uuid.uuid4()
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(own_term("early", issue)))
    add_focus_version(admin, world["case"], 2, world["expert"], snapshot(own_term("late", issue)))
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert [t.term for t in await accepted_terms(conn, world["case"])] == ["late"]
        assert [t.term for t in await accepted_terms(conn, world["case"], 1)] == ["early"]
        assert await accepted_terms(conn, world["case"], 9) == []


async def test_a_topic_the_pack_no_longer_has_gives_no_extra_words(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    gone = {**pack_term("x", uuid.uuid4()), "pack_topic_key": "zz_retired_topic"}
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(gone))
    async with api_db.request(scope_for(world["expert"])) as conn:
        (found,) = await accepted_terms(conn, world["case"])
    assert (found.topic_key, found.abbreviations, found.fact_kinds) == ("zz_retired_topic", (), ())


async def test_someone_with_no_access_sees_no_focus(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(own_term("x", uuid.uuid4())))
    async with api_db.request(scope_for(world["outsider"])) as conn:
        assert await current_focus_version(conn, world["case"]) is None
        assert await has_confirmed_focus(conn, world["case"]) is False
        assert await accepted_terms(conn, world["case"]) == []
