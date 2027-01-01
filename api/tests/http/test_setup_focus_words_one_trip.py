"""Storing the pack's words for an issue costs one network turn, however many words the pack's topic has.

Ticking a word, adding an issue and rewording one all store them. The words, their order on the screen, their ids and
the count of new ones stay as they were with one statement sent and answered per word. Turns are counted by the byte
proxy of the database round-trip tests, which sits between the app's own connections and Postgres.
"""

# ruff: noqa: F811  (the shared fixtures are imported from other test files)

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any, cast

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import MergedPack
from app.features.setup import focus
from tests.http.test_setup_focus_terms import TOPIC, TOPIC_WORDS, UNCOVERED, WORDING, focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import app, crypto, storage, url, world  # noqa: F401
from tests.repository.test_foundation_db_round_trips import Turns, counted  # noqa: F401
from tests.support.db import ClientFor, scope_for
from tests.support.focus import add_focus_issue, add_focus_term

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]


@pytest.fixture
async def api_db(counted: tuple[Callable[..., Database], Turns]) -> AsyncIterator[Database]:
    """The app's database, reached through the proxy that counts turns (which closes it)."""
    database = counted[0](max_size=1)
    await database.open()
    yield database


@pytest.fixture
def turns(counted: tuple[Callable[..., Database], Turns]) -> Turns:
    return counted[1]


def pack_of(*topics: tuple[str, list[str]]) -> MergedPack:
    """A pack whose topics these are, whatever the issue's wording."""
    chosen = [{"key": key, "terms": terms} for key, terms in topics]
    return cast(MergedPack, SimpleNamespace(focus_topics_for=lambda _wording: chosen))


async def store(db: Database, turns: Turns, world: World, issue: uuid.UUID, pack: MergedPack) -> tuple[int, int]:
    """(new words, network turns the storing itself took)."""
    async with db.request(scope_for(world["expert"])) as conn:
        await conn.execute("select 1")
        before = turns.count
        added = await focus.add_pack_terms(conn, world["case"], issue, pack, WORDING)
        return added, turns.count - before


def stored(admin: psycopg.Connection, issue: uuid.UUID) -> list[tuple[Any, ...]]:
    """An issue's words in the order the screen lists them."""
    return admin.execute(
        "select id, term, pack_topic_key, origin, status from app.focus_terms where issue_id = %s"
        " order by created_at, id",
        (issue,),
    ).fetchall()


async def test_many_words_are_stored_in_one_turn_in_pack_order(
    api_db: Database, turns: Turns, world: World, admin: psycopg.Connection
) -> None:
    issue = add_focus_issue(admin, world["case"], text=WORDING)
    first = [f"word {n:02d}" for n in range(30, 0, -1)]  # not in alphabetical order
    pack = pack_of(("topic_a", first), ("topic_b", ["Word 07", "last word"]))  # a word both have is a row for each
    expected = [
        (focus.pack_term_id(issue, topic, word), word, topic, "pack", "suggested")
        for topic, word in [*(("topic_a", w) for w in first), ("topic_b", "Word 07"), ("topic_b", "last word")]
    ]
    assert await store(api_db, turns, world, issue, pack) == (32, 1)  # it was one turn a word
    assert stored(admin, issue) == expected
    times = admin.execute("select count(distinct created_at) from app.focus_terms where issue_id = %s", (issue,))
    assert times.fetchone() == (32,)  # the order is the time each word was stored, not a tie broken by id

    assert await store(api_db, turns, world, issue, pack) == (0, 1)  # all there: nothing new, nothing changed
    assert stored(admin, issue) == expected


async def test_only_the_words_not_there_yet_are_counted_and_the_others_keep_their_state(
    api_db: Database, turns: Turns, world: World, admin: psycopg.Connection
) -> None:
    issue = add_focus_issue(admin, world["case"], text=WORDING)
    own = add_focus_term(admin, world["case"], issue, "Second Word", origin="expert")
    pack = pack_of(("topic_a", ["first word", "second word", "third word"]))
    assert await store(api_db, turns, world, issue, pack) == (2, 1)
    assert [row[1] for row in stored(admin, issue)] == ["Second Word", "first word", "third word"]
    assert stored(admin, issue)[0] == (own, "Second Word", None, "expert", "accepted")
    grown = pack_of(("topic_a", ["first word", "second word", "third word", "a new word"]))  # the pack gained one
    assert (await store(api_db, turns, world, issue, grown))[0] == 1
    assert stored(admin, issue)[-1][1] == "a new word"


async def test_no_words_cost_no_turn(api_db: Database, turns: Turns, world: World, admin: psycopg.Connection) -> None:
    issue = add_focus_issue(admin, world["case"], text=UNCOVERED)
    assert await store(api_db, turns, world, issue, pack_of()) == (0, 0)


async def test_ticking_a_word_the_pack_offers_costs_one_turn_more_than_ticking_your_own(
    client_for: ClientFor, turns: Turns, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    uncovered = add_focus_issue(admin, world["case"], text=UNCOVERED)
    covered = add_focus_issue(admin, world["case"], number=2, text=WORDING)
    warm, own = (
        add_focus_term(admin, world["case"], uncovered, word, origin="expert", status="removed")
        for word in ("weight loss", "night sweats")
    )
    offered = focus.pack_term_id(covered, TOPIC["key"], TOPIC_WORDS[1])

    async def tick(term: uuid.UUID, version: int) -> int:
        before = turns.count
        done = await client.patch(
            url(world, f"focus/terms/{term}"), json={"ticked": True}, headers={"if-match": f'"{version}"'}
        )
        assert done.status_code == 200 and done.json()["ticked"] is True
        return turns.count - before

    await tick(warm, 2)  # the first request also opens what later ones reuse
    own_turns = await tick(own, 2)
    assert await tick(offered, 1) == own_turns + 1  # the topic has many words: it was one turn for each
    assert len(TOPIC_WORDS) > 2
    rows = [row for row in stored(admin, covered) if row[2] == TOPIC["key"]]
    assert [row[1] for row in rows] == TOPIC_WORDS
    assert [row[1] for row in rows if row[4] == "accepted"] == [TOPIC_WORDS[1]]
