"""Slice B, focused review (audit row FR-18): what a new sort moved.

`GET /v1/cases/{id}/focus/searches` carries `moved` once the records are sorted again: how many entries are in an
earlier and in a later group than under the last version that was sorted, and how many joined and left the must-read
core. An entry of the core counts in its own group too, on the screen and here, so the numbers agree with the counts
beside the groups (QA 25 Dec, WRONG-011). Counts only (rule 6: never which entry, never a word). It is left
out when there is nothing to compare: the first sort, or while the new one has not finished or has entries it has not
sorted yet. An entry the earlier sort did not have is not counted as moved but as `added`.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import aconn, app, base, storage, world  # noqa: F401
from tests.support.focus import add_focus_version

pytestmark = pytest.mark.anyio


def confirm(admin: psycopg.Connection, w: dict[str, Any], version: int) -> uuid.UUID:
    return add_focus_version(admin, w["case"], version, w["expert"], {"issues": [], "terms": []})


def sort(
    admin: psycopg.Connection,
    w: dict[str, Any],
    version: uuid.UUID,
    bands: dict[int, str],
    core: tuple[int, ...] = (),
) -> None:
    for n, band in bands.items():
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, %s, 1, '[]', %s, %s)",
            (w["entries"][n], w["case"], version, band, n in core, "period" if n in core else None),
        )


async def searches(client_for: Any, w: dict[str, Any]) -> dict[str, Any]:
    got = await (await client_for(w["expert"])).get(f"{base(w)}/focus/searches")
    assert got.status_code == 200
    body: dict[str, Any] = got.json()
    return body


# Under version 1 (the shared world) entries 1 to 5 are in match, possible, always, unreadable and none.


async def test_a_new_sort_says_how_many_entries_moved_each_way(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    again = {1: "none", 2: "match", 3: "always", 4: "unreadable", 5: "none"}
    sort(admin, world, confirm(admin, world, 2), again, core=(5,))
    # 2 is in an earlier group, 1 is in a later group; 3, 4 and 5 stay, and 5 joined the core.
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 1,
        "later": 1,
        "core_joined": 1,
        "core_left": 0,
        "added": 0,
    }


async def group_counts(client_for: Any, w: dict[str, Any]) -> dict[str, int]:
    got = await (await client_for(w["expert"])).get(f"{base(w)}/entries")
    assert got.status_code == 200
    counts: dict[str, int] = got.json()["counts"]
    return counts


async def test_the_moves_agree_with_the_counts_of_the_groups(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """Entry 1 stays in the core and leaves `match` for `none`: two counts change, so one entry has moved."""
    first = {1: "match", 2: "possible", 3: "always", 4: "unreadable", 5: "none"}
    sort(admin, world, confirm(admin, world, 2), first, core=(1,))
    before = await group_counts(client_for, world)
    sort(admin, world, confirm(admin, world, 3), {**first, 1: "none"}, core=(1,))
    after = await group_counts(client_for, world)
    assert {g: after[g] - before[g] for g in after if after[g] != before[g]} == {"match": -1, "none": 1}
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 0,
        "later": 1,
        "core_joined": 0,
        "core_left": 0,
        "added": 0,
    }


async def test_an_entry_that_only_leaves_the_core_has_not_moved(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    same = {1: "match", 2: "possible", 3: "always", 4: "unreadable", 5: "none"}
    sort(admin, world, confirm(admin, world, 2), same, core=(1, 3))
    before = await group_counts(client_for, world)
    sort(admin, world, confirm(admin, world, 3), same, core=(1,))
    assert await group_counts(client_for, world) == before
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 0,
        "later": 0,
        "core_joined": 0,
        "core_left": 1,
        "added": 0,
    }


async def test_a_new_sort_that_moved_nothing_says_so(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    same = {1: "match", 2: "possible", 3: "always", 4: "unreadable", 5: "none"}
    sort(admin, world, confirm(admin, world, 2), same)
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 0,
        "later": 0,
        "core_joined": 0,
        "core_left": 0,
        "added": 0,
    }


async def test_a_version_never_sorted_is_passed_over(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    confirm(admin, world, 2)
    sort(
        admin, world, confirm(admin, world, 3), {1: "possible", 2: "possible", 3: "always", 4: "unreadable", 5: "none"}
    )
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 0,
        "later": 1,
        "core_joined": 0,
        "core_left": 0,
        "added": 0,
    }


async def test_an_entry_the_last_sort_did_not_have_is_added_not_moved(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    admin.execute("delete from app.entry_focus_scores where entry_id = %s", (world["entries"][5],))
    same = {1: "match", 2: "possible", 3: "always", 4: "unreadable", 5: "match"}
    sort(admin, world, confirm(admin, world, 2), same)
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 0,
        "later": 0,
        "core_joined": 0,
        "core_left": 0,
        "added": 1,
    }


async def test_the_numbers_explain_every_count_that_changed(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """Entry 5 goes from `none` to `match` and joins the core; entry 4, new to the sort, is in `always` and the core."""
    admin.execute("delete from app.entry_focus_scores where entry_id = %s", (world["entries"][4],))
    sort(
        admin,
        world,
        confirm(admin, world, 2),
        {1: "match", 2: "possible", 3: "always", 4: "always", 5: "match"},
        core=(4, 5),
    )
    assert (await searches(client_for, world))["moved"] == {
        "earlier": 1,
        "later": 0,
        "core_joined": 2,
        "core_left": 0,
        "added": 1,
    }


async def test_nothing_is_said_of_a_first_sort_or_of_one_not_finished(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    assert "moved" not in await searches(client_for, world)
    confirm(admin, world, 2)
    assert "moved" not in await searches(client_for, world)


async def test_nothing_is_said_while_some_entries_are_not_sorted_yet(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    sort(admin, world, confirm(admin, world, 2), {1: "none", 2: "possible", 3: "always", 4: "unreadable"})
    assert (await (await client_for(world["expert"])).get(f"{base(world)}/entries")).json()["status"] == "partial"
    assert "moved" not in await searches(client_for, world)
