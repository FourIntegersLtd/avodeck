"""A run says when the packs it was sorted under are not the ones its version froze (decision 0048): `rules_changed`.
A version confirmed before pack versions were recorded has none to compare with, so its runs say nothing changed."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.core.contracts import focus
from app.core.db import Database
from tests.repository.test_foundation_focus_status import world  # noqa: F401  (fixture)
from tests.support.db import scope_for
from tests.support.focus import add_focus_version

pytestmark = pytest.mark.anyio

FROZEN = {"jurisdiction": "zz@1.0.0", "specialty": "zz-specialty@1.0.0"}


@pytest.mark.parametrize(
    ("snapshot", "sorted_under", "changed"),
    [
        ({"pack_versions": FROZEN}, FROZEN, False),
        ({"pack_versions": FROZEN}, {**FROZEN, "specialty": "zz-specialty@1.1.0"}, True),
        ({"pack_versions": FROZEN}, {**FROZEN, "overlay": "zz/zz-specialty@1.0.0"}, True),
        ({"pack_versions": None}, FROZEN, False),
        ({}, FROZEN, False),
    ],
)
async def test_a_run_says_whether_the_rules_changed_since_the_focus_was_confirmed(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
    snapshot: dict[str, Any],
    sorted_under: dict[str, str],
    changed: bool,
) -> None:
    version = add_focus_version(
        admin,
        world["case"],
        1,
        world["expert"],
        {"issues": [], "terms": [], "rule_set": 2, "routes": ["words"], **snapshot},
    )
    admin.execute(
        "insert into app.focus_route_runs (case_id, focus_version_id, route, status, pack_versions, rule_set,"
        " started_at, finished_at) values (%s, %s, 'words', 'ran', %s, 2, now(), now())",
        (world["case"], version, Jsonb(sorted_under)),
    )
    async with api_db.request(scope_for(world["expert"])) as conn:
        (run,) = await focus.route_runs(conn, world["case"], 1)
    assert run.rules_changed is changed
