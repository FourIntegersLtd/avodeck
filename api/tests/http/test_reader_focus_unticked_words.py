"""Slice B, focused review (audit row R9-04): the reading order says when it still rests on words we have unticked.

Migration 0384 unticked the words an earlier confirm had ticked by itself; until the expert confirms the issues again
the records stay sorted by the old ones. `GET /entries` carries how many (`unticked_for_you`), in every list and while
the records are being sorted, for everyone who may see the list, and nothing when there are none. It is a count: which
words they are is not said.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import aconn, app, base, storage, world  # noqa: F401
from tests.support.focus import add_focus_term
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _untick(admin: psycopg.Connection, w: dict[str, Any], *words: str) -> None:
    """What migration 0384 leaves behind: the pack's words, unticked and marked."""
    issue = admin.execute("select issue_id from app.focus_terms where id = %s", (w["term"],)).fetchone()
    assert issue is not None
    for word in words:
        term = add_focus_term(admin, w["case"], issue[0], word, status="removed")
        admin.execute("update app.focus_terms set unticked_for_you = true where id = %s", (term,))


async def _get(client: Any, w: dict[str, Any], **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/entries", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


async def test_every_list_says_how_many_words_we_unticked(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    _untick(admin, world, "first word", "second word")
    for who in ("expert", "assistant", "viewer"):
        client = await client_for(world[who])
        for params in ({}, {"core": True}, {"pile": "match"}, {"pile": "none"}):
            got = await _get(client, world, **params)
            assert got["unticked_for_you"] == 2, (who, params)
            assert "first word" not in str(got)


async def test_nothing_is_said_when_nothing_was_unticked_or_the_words_are_confirmed_again(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    assert "unticked_for_you" not in await _get(client, world)
    _untick(admin, world, "first word")
    assert (await _get(client, world))["unticked_for_you"] == 1
    admin.execute("update app.focus_terms set unticked_for_you = false where case_id = %s", (world["case"],))
    assert "unticked_for_you" not in await _get(client, world)


async def test_it_is_said_while_the_records_are_first_being_sorted(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    _untick(admin, world, "first word")
    admin.execute("delete from app.entry_focus_scores where case_id = %s", (world["case"],))
    job = seed.job(world["case"], kind="score_focus")
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    got = await _get(await client_for(world["expert"]), world, core=True)
    assert (got["status"], got["unticked_for_you"]) == ("scoring", 1)
