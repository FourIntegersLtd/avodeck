"""Slice F: words we unticked for the expert stop signing until they confirm their issues again (R9-04).

Migration 0384 unticked the suggested words nobody had ticked, but the version the expert confirmed still holds them,
so the records stay sorted by them and the report still names them. The final check then has a row of its own,
`words_confirmed`, that fails with a way to the issues; signing asks again. With nothing unticked there is no such row.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from app.core.storage import CaseFileStorage
from tests.fixtures.report.focus import confirm_focus, draw_sample, set_choice
from tests.fixtures.report.world import CLEAN, Reads, World, make_ready, store_signature
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    SIGN,
    aconn,
    app,
    code,
    combo,
    flag,
    reads,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag")]

KEY = "words_confirmed"
TO_ISSUES = {"screen": "issues", "item": "confirm"}
Steps = dict[str, Callable[[], Any]]


@pytest.fixture
async def ready(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    storage: CaseFileStorage,  # noqa: F811
) -> World:
    """A focused report with everything else done: only the words can stop it."""
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await store_signature(storage, admin, world)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    return world


def untick_for_them(admin: psycopg.Connection, w: World) -> None:
    """What migration 0384 leaves: the words removed and marked, the confirmed version as it was."""
    done = admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where case_id = %s", (w.case,)
    )
    assert done.rowcount == 2


def rows(run: dict[str, Any], key: str = KEY) -> list[dict[str, Any]]:
    return [r for r in run["results"] if r["key"] == key]


async def test_words_unticked_for_the_expert_fail_the_check_and_signing_until_they_confirm_again(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    untick_for_them(admin, ready)
    await steps["build"]()
    run = await steps["check"]()

    assert {r["key"] for r in run["results"] if r["outcome"] == "failed"} == {KEY}
    [found] = rows(run)
    assert found["fix"] == TO_ISSUES and found["fixes"] == [TO_ISSUES]
    assert run["passed"] is False and run["ready"] is False and run["current"] is True
    refused = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    # the next confirm clears the marks (slice C): the row goes, and nothing else is in the way
    admin.execute("update app.focus_terms set unticked_for_you = false where case_id = %s", (ready.case,))
    stale = (await (await client_for(ready.expert)).get(ready.url("report/final-check/latest"))).json()
    assert stale["current"] is False
    run = await steps["check"]()
    assert run["passed"] is True and rows(run) == []
    signed = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text


async def test_words_unticked_after_the_check_passed_stop_signing_and_the_old_answer(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True and run["ready"] is True and rows(run) == []
    untick_for_them(admin, ready)

    client = await client_for(ready.expert)
    latest = (await client.get(ready.url("report/final-check/latest"))).json()
    assert latest["current"] is False and latest["ready"] is False
    refused = await client.post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_with_focused_review_off_the_words_are_not_used_and_do_not_stop_the_report(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    untick_for_them(admin, ready)
    set_choice(admin, ready.case, ready.expert, False)
    await steps["build"]()
    run = await steps["check"]()
    assert rows(run) == [] and run["passed"] is True
