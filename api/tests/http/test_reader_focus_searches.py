"""Slice B, focused review (decision 0048): how each search went.

`GET /v1/cases/{id}/focus/searches`: the current confirmed version and one row for each search it froze, in a fixed
order: `ran`, `partial`, `failed`, `nothing` (the version froze it and it had nothing to look for, such as a pack with
no codes), `off` (switched off: the version did not freeze it), or `not_finished` when nothing is recorded for it yet,
and nothing else: no count of what it found (seventh review C.1). Never a word, a reason or an id from the records
(rule 6). A version confirmed before the searches were recorded lists none: nothing is claimed about it. The same people
may ask as for the entry list: an outsider gets 404, as does everyone with focused review off.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import aconn, app, base, storage, world  # noqa: F401
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

ALL = ["words", "codes", "meaning", "rules", "ai_read"]


def freeze(admin: psycopg.Connection, w: dict[str, Any], routes: list[str]) -> uuid.UUID:
    snapshot: dict[str, object] = {"issues": [], "terms": [], "rule_set": 2, "routes": routes, "pack_versions": {}}
    return add_focus_version(admin, w["case"], 2, w["expert"], snapshot)


def ran(
    admin: psycopg.Connection, w: dict[str, Any], version: uuid.UUID, route: str, status: str, *counts: int
) -> None:
    considered, raised, not_covered = counts or (0, 0, 0)
    admin.execute(
        "insert into app.focus_route_runs (case_id, focus_version_id, route, status, considered, raised, not_covered,"
        " pack_versions, rule_set, started_at, finished_at) values (%s, %s, %s, %s, %s, %s, %s, '{}', 2, now(), now())",
        (w["case"], version, route, status, considered, raised, not_covered),
    )


async def test_each_frozen_search_says_how_it_went(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = freeze(admin, world, ALL)
    ran(admin, world, version, "rules", "failed", 0, 0, 5)
    ran(admin, world, version, "words", "ran", 5, 2, 0)
    ran(admin, world, version, "meaning", "partial", 3, 1, 2)
    ran(admin, world, version, "codes", "off")
    got = await (await client_for(world["expert"])).get(f"{base(world)}/focus/searches")
    assert got.status_code == 200
    rows = [("words", "ran"), ("codes", "nothing"), ("meaning", "partial"), ("rules", "failed")]
    rows += [("ai_read", "not_finished")]
    keys = ("route", "status")  # no count: how many a search found could say why an unread page is listed (C.1)
    assert got.json() == {"focus_version": 2, "searches": [dict(zip(keys, r, strict=True)) for r in rows]}


async def test_a_search_switched_off_is_not_one_that_had_nothing_to_look_for(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """Both record a run that is `off`; whether the version froze the search tells them apart, as in the report."""
    version = freeze(admin, world, ["words", "codes"])
    ran(admin, world, version, "words", "ran", 5, 1, 0)
    ran(admin, world, version, "codes", "off")
    ran(admin, world, version, "ai_read", "off")
    got = (await (await client_for(world["expert"])).get(f"{base(world)}/focus/searches")).json()
    assert [(s["route"], s["status"]) for s in got["searches"]] == [
        ("words", "ran"),
        ("codes", "nothing"),
        ("ai_read", "off"),
    ]


async def test_only_the_searches_of_the_current_version_are_listed(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    ran(admin, world, world["version"], "words", "ran", 5, 1, 0)  # an older version's run says nothing of this one
    freeze(admin, world, ["codes", "words"])
    got = (await (await client_for(world["expert"])).get(f"{base(world)}/focus/searches")).json()
    assert [(s["route"], s["status"]) for s in got["searches"]] == [
        ("words", "not_finished"),
        ("codes", "not_finished"),
    ]


async def test_a_version_from_before_the_searches_were_recorded_claims_nothing(
    client_for: Any,
    world: dict[str, Any],  # noqa: F811
) -> None:
    got = (await (await client_for(world["expert"])).get(f"{base(world)}/focus/searches")).json()
    assert got == {"focus_version": 1, "searches": []}


async def test_nothing_confirmed_yet(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    fresh = seed.case(seed.org(kind="personal", members={world["expert"]: "owner"}), world["expert"], status="active")
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (fresh, world["expert"]),
    )
    got = await (await client_for(world["expert"])).get(f"/v1/cases/{fresh}/focus/searches")
    assert (got.status_code, got.json()) == (200, {"focus_version": None, "searches": []})


async def test_who_may_ask(client_for: Any, admin: psycopg.Connection, world: dict[str, Any]) -> None:  # noqa: F811
    url = f"{base(world)}/focus/searches"
    for who, status in (("viewer", 200), ("assistant", 200), ("stranger", 404)):
        assert (await (await client_for(world[who])).get(url)).status_code == status, who
    expert = await client_for(world["expert"])
    assert (await expert.get(f"/v1/cases/{uuid.uuid4()}/focus/searches")).status_code == 404
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    assert (await expert.get(url)).status_code == 404


async def test_a_new_sort_says_nothing_of_which_entries_it_moved(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """One entry joining those found, or the core, would say why that page is listed before it is read."""
    version = freeze(admin, world, ["words"])
    ran(admin, world, version, "words", "ran", 5, 1, 0)
    for entry in world["entries"].values():
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, 'match', 1, '[]', true, 'period')",
            (entry, world["case"], version),
        )
    got = (await (await client_for(world["expert"])).get(f"{base(world)}/focus/searches")).json()
    assert got == {"focus_version": 2, "searches": [{"route": "words", "status": "ran"}]}
