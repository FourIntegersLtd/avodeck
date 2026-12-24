"""Screen 06b: the date of the event the case is about (decision 0039, Safeguards: always-shown records).

The expert may give one date; records from around it are always put in front of them. `PUT /focus/index-date` sets
or clears it (named expert only, `question.confirm`, flag `focus_filter`); `GET /focus` shows it. Like a word, it
takes effect only in the next version: `POST /focus/confirm` writes it into the snapshot as `index_date` (left out
when there is none, so a case without one compares equal to its older versions), the focus says `pending_changes`
while it differs from the last version, and a changed date makes a new version and one new scoring. A date in the
future, or one that is not a date, is refused with 422. The date is never logged.

Since decision 0048 the date does not stand in for the period the expert reads in full: a new confirm needs a period
(`arrange` sets one), and the date is kept beside it. Only a version confirmed before the period existed is still
read through its date.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS, focus_index_date
from tests.http.test_setup_focus_confirm import arrange, focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for

pytestmark = pytest.mark.anyio

PATH = "focus/index-date"
EVENT = (date.today() - timedelta(days=40)).isoformat()
LATER = (date.today() - timedelta(days=10)).isoformat()


async def test_the_date_is_set_shown_and_cleared(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(url(world, "focus"))).json()["index_date"] is None
    done = await client.put(url(world, PATH), json={"index_date": EVENT})
    assert done.status_code == 200 and done.json() == {"index_date": EVENT}
    assert (await client.get(url(world, "focus"))).json()["index_date"] == EVENT
    cleared = await client.put(url(world, PATH), json={"index_date": None})
    assert cleared.status_code == 200 and cleared.json() == {"index_date": None}
    assert (await client.get(url(world, "focus"))).json()["index_date"] is None


async def test_a_date_in_the_future_or_that_is_not_a_date_is_refused(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json={"index_date": EVENT})
    tomorrow_and_more = (date.today() + timedelta(days=3)).isoformat()
    for bad in (tomorrow_and_more, "2999-01-01", "01/02/2025", "2025-13-40", "2025-02-30", "", "last spring", 20250101):
        refused = await client.put(url(world, PATH), json={"index_date": bad})
        assert refused.status_code == 422, bad
    assert (await client.put(url(world, PATH), json={})).status_code == 422  # a clear is said, not left out
    assert (await client.get(url(world, "focus"))).json()["index_date"] == EVENT  # nothing was changed


async def test_only_the_named_expert_sets_it_and_others_see_it(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, seed: Any
) -> None:
    expert = await client_for(world["expert"])
    await expert.put(url(world, PATH), json={"index_date": EVENT})
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        seed.flag("focus_filter", "person", world[person])
        client = await client_for(world[person])
        refused = await client.put(url(world, PATH), json={"index_date": LATER})
        assert refused.status_code == status, person
    for person in ("assistant", "viewer"):
        shown = await (await client_for(world[person])).get(url(world, "focus"))
        assert shown.json()["index_date"] == EVENT, person
    assert (await expert.get(url(world, "focus"))).json()["index_date"] == EVENT


async def test_another_experts_case_is_not_found_and_with_the_flag_off_there_is_no_route(
    client_for: ClientFor, world: dict[str, uuid.UUID]
) -> None:
    client = await client_for(world["expert"])  # the flag is not on
    assert (await client.put(url(world, PATH), json={"index_date": EVENT})).status_code == 404
    unknown = f"/v1/cases/{uuid.uuid4()}/{PATH}"
    assert (await client.put(unknown, json={"index_date": EVENT})).status_code == 404


async def test_confirming_writes_the_date_into_the_version_and_the_contract_reads_it(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json={"index_date": EVENT})
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 1
    snap = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snap is not None and snap[0]["index_date"] == EVENT
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"]) == date.fromisoformat(EVENT)


async def test_a_version_without_a_date_leaves_the_key_out(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json={"index_date": EVENT})
    await client.put(url(world, PATH), json={"index_date": None})  # given and then taken back
    await client.post(url(world, "focus/confirm"))
    snap = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snap is not None and "index_date" not in snap[0]
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus_index_date(conn, world["case"]) is None
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False


def scoring_jobs(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> int:
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = %s", (world["case"], SCORE_FOCUS)
    ).fetchone()
    assert row is not None
    return int(row[0])


def finish_scoring(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    for status in ("running", "done"):
        admin.execute(
            "update app.jobs set status = %s where case_id = %s and kind = %s and status = %s",
            (status, world["case"], SCORE_FOCUS, "queued" if status == "running" else "running"),
        )


async def test_a_changed_or_cleared_date_is_pending_until_confirmed_and_then_scores_again(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])

    async def pending() -> bool:
        return bool((await client.get(url(world, "focus"))).json()["pending_changes"])

    await client.post(url(world, "focus/confirm"))
    assert await pending() is False
    assert scoring_jobs(admin, world) == 1
    finish_scoring(admin, world)  # the scoring of version 1 has finished (a waiting job would be reused)

    await client.put(url(world, PATH), json={"index_date": EVENT})  # given after the confirm
    assert await pending() is True
    done = (await client.post(url(world, "focus/confirm"))).json()
    assert (done["version"], done["changed"]) == (2, True)
    assert await pending() is False
    assert scoring_jobs(admin, world) == 2  # a new scoring was queued, one
    finish_scoring(admin, world)

    await client.put(url(world, PATH), json={"index_date": LATER})  # changed
    assert await pending() is True
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 3
    assert scoring_jobs(admin, world) == 3
    finish_scoring(admin, world)

    await client.put(url(world, PATH), json={"index_date": LATER})  # the same again
    assert await pending() is False

    await client.put(url(world, PATH), json={"index_date": None})  # cleared
    assert await pending() is True
    cleared = (await client.post(url(world, "focus/confirm"))).json()
    assert (cleared["version"], cleared["changed"]) == (4, True)
    assert await pending() is False
    assert scoring_jobs(admin, world) == 4


async def test_a_date_set_and_taken_back_before_confirming_is_not_pending(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    await client.put(url(world, PATH), json={"index_date": EVENT})
    await client.put(url(world, PATH), json={"index_date": None})
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is False


async def test_the_date_is_not_logged(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json={"index_date": EVENT})
    await client.put(url(world, PATH), json={"index_date": "not a date"})
    printed = "\n".join(r.getMessage() for r in caplog.records)
    assert EVENT not in printed and "not a date" not in printed


async def test_a_refused_date_is_never_echoed_back_in_the_error(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    future = (date.today() + timedelta(days=9)).isoformat()
    for bad in (future, "2025-02-30", "last spring 1999"):
        refused = await client.put(url(world, PATH), json={"index_date": bad})
        assert refused.status_code == 422, bad
        assert refused.json()["error"]["code"] == "invalid"
        assert "last spring" not in refused.text and future not in refused.text and "2025-02-30" not in refused.text
