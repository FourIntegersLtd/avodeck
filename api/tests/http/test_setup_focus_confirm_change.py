"""Screen 06b: what a confirm changes, said plainly.

- FR-18: a confirm that makes a new version answers with how many entries had to be read in full before it and how many
  must be now. The number before is what the last sort stored, or the same count for the earlier dates while there is
  none. It gives no numbers for a first confirm, or for one that changes nothing, and never a time.
- With every issue taken out, a case confirmed before can be confirmed again: the version then holds no issue, and the
  words we unticked are no longer counted. A case never confirmed, or with no dates, still has nothing to confirm.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from app.core.errors import ApiError
from app.features.setup.routes_focus import add_focus_words
from tests.http.test_setup_focus_confirm import arrange, confirm, focus_on  # noqa: F401
from tests.http.test_setup_focus_core_count import DATES, END, add_records
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for
from tests.support.focus import add_focus_version

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]
SHORTER = {**DATES, "end": (END - timedelta(days=1)).isoformat()}  # one entry fewer


def numbers(out: dict[str, Any]) -> tuple[Any, Any]:
    return out["must_read_before"], out["must_read_now"]


async def test_a_confirm_says_how_many_entries_had_to_be_read_before_and_now(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    add_records(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, "focus/period"), json=DATES)
    first = (await confirm(client, world)).json()
    assert first["changed"] is True and numbers(first) == (None, None)  # there is no number before the first
    await client.put(url(world, "focus/period"), json=SHORTER)
    second = (await confirm(client, world)).json()
    assert (second["version"], *numbers(second)) == (2, 5, 4)
    again = (await confirm(client, world)).json()
    assert again["changed"] is False and numbers(again) == (None, None)


async def test_the_number_before_is_what_the_last_sort_stored(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    add_records(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, "focus/period"), json=DATES)
    await confirm(client, world)
    # the sort finished, and what it stored is not what a count would say now (a date was corrected since)
    admin.execute(
        "insert into app.entry_focus_scores (case_id, entry_id, focus_version_id, band, score, core, core_reason)"
        " select v.case_id, e.id, v.id, 'none', 0, true, 'period' from app.focus_versions v"
        " join app.cases c on c.id = v.case_id join app.record_entries e on e.bundle_id = c.bundle_id"
        " where v.case_id = %s order by e.id limit 3",
        (world["case"],),
    )
    admin.execute(
        "insert into app.focus_route_runs"
        " (case_id, focus_version_id, route, status, pack_versions, rule_set, started_at, finished_at)"
        " select v.case_id, v.id, r, 'ran', '{}', 2, now(), now() from app.focus_versions v,"
        " jsonb_array_elements_text(v.snapshot -> 'routes') r where v.case_id = %s",
        (world["case"],),
    )
    admin.execute("update app.jobs set status = 'running' where case_id = %s", (world["case"],))
    admin.execute("update app.jobs set status = 'done' where case_id = %s", (world["case"],))
    await client.put(url(world, "focus/period"), json=SHORTER)
    assert numbers((await confirm(client, world)).json()) == (3, 4)


async def test_a_version_from_before_there_was_a_must_read_group_gives_no_number(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    add_records(admin, world)
    add_focus_version(admin, world["case"], 1, world["expert"], {"issues": [], "terms": []})
    client = await client_for(world["expert"])
    await client.put(url(world, "focus/period"), json=DATES)
    out = (await confirm(client, world)).json()
    assert out["version"] == 2 and numbers(out) == (None, None)


# --- every issue taken out ---------------------------------------------------------------------------------------


async def take_all_out(client: Any, world: World) -> None:
    for issue in (await client.get(url(world, "focus"))).json()["issues"]:
        if issue["status"] != "removed":
            out = await client.patch(
                url(world, f"focus/issues/{issue['id']}"),
                json={"remove": True},
                headers={"if-match": f'"{issue["version"]}"'},
            )
            assert out.status_code == 200


async def test_with_every_issue_taken_out_one_confirm_puts_that_in_force_and_clears_the_unticked_words(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    await confirm(client, world)
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where id = %s", (ids["pack"],)
    )
    await take_all_out(client, world)
    waiting = (await client.get(url(world, "focus"))).json()
    assert (waiting["pending_changes"], waiting["unticked_for_you"]) == (True, 1)

    done = await confirm(client, world)
    assert done.status_code == 200
    out = done.json()
    assert (out["version"], out["issues"], out["words"], out["changed"]) == (2, 0, 0, True)
    after = (await client.get(url(world, "focus"))).json()
    assert (after["version"], after["pending_changes"], after["unticked_for_you"]) == (2, False, 0)
    assert (await confirm(client, world)).json()["changed"] is False


async def test_with_every_issue_taken_out_and_no_dates_there_is_nothing_to_confirm(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await confirm(client, world)
    await take_all_out(client, world)
    admin.execute(
        "update app.focus_settings set period_start = null, period_end = null where case_id = %s", (world["case"],)
    )
    refused = await confirm(client, world)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "no_issues"


async def test_words_from_a_spot_check_are_never_dropped_because_there_is_no_issue_to_hold_them(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await confirm(client, world)
    await take_all_out(client, world)
    seen = (await client.get(url(world, "focus"))).json()["fingerprint"]
    with pytest.raises(ApiError) as refused:
        async with api_db.request(scope_for(world["expert"])) as conn:
            await add_focus_words(conn, world["case"], world["expert"], ("ferritin",), seen=seen)
    assert (refused.value.code, refused.value.status) == ("no_issues", 409)
    count = admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert count == (1,)
