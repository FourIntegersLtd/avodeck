"""Screen 06b, second pass on decision 0039: what is in force after the first confirm.

A confirmed focus version is never edited. Any later change (tick, untick, add a word, add or reword an issue) takes
effect only in the next version, recorded by `POST /focus/confirm`, so `GET /focus` says `pending_changes` while the
issues and ticked words differ from the last confirmed version (the server compares; the browser never does). A
confirm that finds nothing changed still queues the scoring again when the last scoring failed or never started. A
word the model suggested but nobody ticked is accepted when the expert types it. Two issues added at the same moment
get different numbers.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS
from app.features.setup import focus
from tests.http.test_setup_focus_confirm import arrange
from tests.http.test_setup_focus_terms import WORDING
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term

pytestmark = pytest.mark.anyio


@pytest.fixture
def focus_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


async def pending(client: Any, world: dict[str, uuid.UUID]) -> bool:
    shown = await client.get(url(world, "focus"))
    assert shown.status_code == 200
    return bool(shown.json()["pending_changes"])


# --- changes after the first confirm -----------------------------------------------------------------------------


async def test_nothing_is_confirmed_yet_so_the_changes_are_pending(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    assert await pending(client, world) is False  # no issue: nothing to confirm
    arrange(admin, world)
    assert await pending(client, world) is True


async def test_right_after_confirming_nothing_is_pending_even_for_an_issue_the_pack_covers(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """The server's comparison builds what a confirm would record, including the pack's words for a letter issue
    that has none stored yet, so it agrees with the confirm that follows."""
    arrange(admin, world)
    add_focus_issue(admin, world["case"], number=4, text=WORDING)  # a letter issue; its pack words are not stored yet
    client = await client_for(world["expert"])
    assert await pending(client, world) is True
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is True
    assert await pending(client, world) is False
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False


async def test_each_change_after_a_confirm_is_pending_until_it_is_confirmed(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    rows = arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    assert await pending(client, world) is False

    added = await client.post(url(world, f"focus/issues/{rows['own']}/terms"), json={"term": "audit trail"})
    assert added.status_code == 201
    assert await pending(client, world) is True  # the word is not in the confirmed version
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 2
    assert await pending(client, world) is False

    off = await client.patch(
        url(world, f"focus/terms/{rows['pack']}"), json={"ticked": False}, headers={"if-match": '"2"'}
    )
    assert off.status_code == 200 and await pending(client, world) is True
    await client.post(url(world, "focus/confirm"))
    assert await pending(client, world) is False

    own = await client.post(url(world, "focus/issues"), json={"text": "Whether the records were kept"})
    assert own.status_code == 201 and await pending(client, world) is True
    await client.post(url(world, "focus/confirm"))
    assert await pending(client, world) is False

    reworded = await client.patch(
        url(world, f"focus/issues/{own.json()['id']}"),
        json={"text": "Whether the records were kept in full"},
        headers={"if-match": own.headers["etag"]},
    )
    assert reworded.status_code == 200 and await pending(client, world) is True
    out = (await client.post(url(world, "focus/confirm"))).json()
    assert out["changed"] is True and await pending(client, world) is False


async def test_a_change_undone_before_confirming_is_not_pending(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    rows = arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    path = url(world, f"focus/terms/{rows['pack']}")
    await client.patch(path, json={"ticked": False}, headers={"if-match": '"2"'})
    assert await pending(client, world) is True
    await client.patch(path, json={"ticked": True}, headers={"if-match": '"3"'})
    assert await pending(client, world) is False  # the same words as the confirmed version


async def test_someone_who_can_only_read_sees_the_same_answer(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, seed: Any
) -> None:
    rows = arrange(admin, world)
    for person in ("assistant", "viewer"):
        seed.flag("focus_filter", "person", world[person])
    expert = await client_for(world["expert"])
    await expert.post(url(world, "focus/confirm"))
    await expert.post(url(world, f"focus/issues/{rows['own']}/terms"), json={"term": "audit trail"})
    for person in ("assistant", "viewer"):
        client = await client_for(world[person])
        assert await pending(client, world) is True, person


# --- scoring that did not finish ---------------------------------------------------------------------------------


def jobs(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[str]:
    rows = admin.execute(
        "select status from app.jobs where case_id = %s and kind = %s order by created_at", (world["case"], SCORE_FOCUS)
    ).fetchall()
    return [str(r[0]) for r in rows]


def move_job(admin: psycopg.Connection, world: dict[str, uuid.UUID], state: str) -> None:
    """The newest scoring job reaches `state` through the allowed steps (queued, running, then the end state)."""
    if state != "queued":
        admin.execute(
            "update app.jobs set status = 'running' where case_id = %s and kind = %s", (world["case"], SCORE_FOCUS)
        )
    if state not in ("queued", "running"):
        admin.execute(
            "update app.jobs set status = %s where case_id = %s and kind = %s", (state, world["case"], SCORE_FOCUS)
        )


@pytest.mark.parametrize("ended", ["failed", "done"])
async def test_confirming_again_queues_scoring_again_when_it_failed_or_never_gave_scores(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, ended: str
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    move_job(admin, world, ended)
    again = (await client.post(url(world, "focus/confirm"))).json()
    assert (again["version"], again["changed"], again["scoring_queued"]) == (1, False, True)
    assert jobs(admin, world) == [ended, "queued"]
    third = (await client.post(url(world, "focus/confirm"))).json()  # one is waiting now: none is added
    assert (third["changed"], third["scoring_queued"]) == (False, False)
    assert jobs(admin, world) == [ended, "queued"]


@pytest.mark.parametrize("state", ["queued", "running", "paused"])
async def test_confirming_again_does_not_queue_scoring_that_is_already_under_way(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, state: str
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    move_job(admin, world, state)
    again = (await client.post(url(world, "focus/confirm"))).json()
    assert (again["changed"], again["scoring_queued"]) == (False, False)
    assert jobs(admin, world) == [state]


# --- a word the model suggested --------------------------------------------------------------------------------


async def test_typing_a_word_the_model_suggested_ticks_it(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    issue = add_focus_issue(admin, world["case"], origin="expert", text="She alleges that the diagnosis was delayed.")
    suggested = add_focus_term(admin, world["case"], issue, "colonoscopy", origin="ai", status="suggested")
    client = await client_for(world["expert"])
    typed = await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "Colonoscopy"})
    assert typed.status_code == 201
    assert (typed.json()["id"], typed.json()["status"], typed.json()["ticked"]) == (str(suggested), "accepted", True)
    # a word that is ticked already is still refused as a repeat
    assert (
        await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "colonoscopy"})
    ).status_code == 409


# --- two issues added at the same moment ------------------------------------------------------------------------


async def test_issues_added_at_the_same_moment_each_get_their_own_number(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    focus_on: None,
    admin: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A double tap or two tabs: every request reads the same highest number before any of them has saved."""
    real = focus.add_pack_terms

    async def slow(*args: Any, **kwargs: Any) -> int:
        await asyncio.sleep(0.2)  # the new row is not committed while the others pick their number
        return await real(*args, **kwargs)

    monkeypatch.setattr(focus, "add_pack_terms", slow)
    client = await client_for(world["expert"])
    done = await asyncio.gather(
        *(client.post(url(world, "focus/issues"), json={"text": f"Whether step {n} was taken"}) for n in range(4))
    )
    assert [d.status_code for d in done] == [201, 201, 201, 201]
    numbers = admin.execute(
        "select number from app.focus_issues where case_id = %s order by number", (world["case"],)
    ).fetchall()
    assert numbers == [(1,), (2,), (3,), (4,)]
