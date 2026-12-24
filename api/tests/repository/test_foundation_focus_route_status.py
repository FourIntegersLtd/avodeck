"""What the reader and the report read about the searches of a sort (decision 0048): `core_entries`, `entry_raises`,
`route_runs`, and a `scoring_status` that is ready only when every route the version froze has a run record.

A version confirmed before routes were recorded (rule set 1) has none to wait for.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.repository.test_foundation_focus_status import score, sort_job, status, world  # noqa: F401  (fixture)
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed
from tests.support.set_aside import SET_ASIDE, SetAside, mark_page

pytestmark = pytest.mark.anyio


def frozen(*routes: str, rule_set: int = focus.FOCUS_RULE_SET) -> dict[str, Any]:
    return {"issues": [], "terms": [], "rule_set": rule_set, "routes": list(routes), "pack_versions": {}}


def ran(admin: psycopg.Connection, world: dict[str, Any], version: uuid.UUID, route: str, state: str = "ran") -> None:  # noqa: F811
    admin.execute(
        "insert into app.focus_route_runs (case_id, focus_version_id, route, status, pack_versions, rule_set,"
        " started_at, finished_at) values (%s, %s, %s, %s, '{}', 2, now(), now())",
        (world["case"], version, route, state),
    )


async def test_ready_waits_for_a_run_record_of_every_route_the_version_froze(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", "meaning"))
    score(admin, world, version)
    sort_job(admin, seed, world, "running", "done", age=10)
    assert await status(api_db, world) == "idle"
    ran(admin, world, version, "words")
    assert await status(api_db, world) == "idle"
    ran(admin, world, version, "meaning", "failed")
    assert await status(api_db, world) == "ready", "a failed route is stated; it does not hold the piles back"
    sort_job(admin, seed, world, "running", "failed")
    assert await status(api_db, world) == "failed", "a failed sort is never ready, whatever run records it left"


async def test_a_run_of_an_earlier_version_does_not_count_for_the_newest(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    ran(admin, world, first, "words")
    second = add_focus_version(admin, world["case"], 2, world["expert"], frozen("words"))
    score(admin, world, second)
    assert await status(api_db, world) == "idle"


async def test_a_version_from_before_routes_were_recorded_has_none_to_wait_for(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    score(admin, world, add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", rule_set=1)))
    assert await status(api_db, world) == "ready"


async def test_the_core_the_raises_and_the_runs_are_read_for_the_version_asked_for(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words", "meaning"))
    add_focus_version(admin, world["case"], 2, world["expert"], frozen("words"))
    entry, term = world["entries"][0], uuid.uuid4()
    score(admin, world, first)
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'undated' where entry_id = %s", (entry,)
    )
    admin.execute(
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, term_id, mention, word_ids)"
        " values (%s, %s, %s, 'words', %s, 'family', '{w1,w2}')",
        (entry, world["case"], first, term),
    )
    ran(admin, world, first, "meaning", "off")
    ran(admin, world, first, "words")
    for who, version, seen in (("expert", 1, True), ("expert", None, False), ("outsider", 1, False)):
        async with api_db.request(scope_for(world[who])) as conn:
            core = await focus.core_entries(conn, world["case"], version)
            raises = await focus.entry_raises(conn, world["case"], version)
            runs = await focus.route_runs(conn, world["case"], version)
        if not seen:
            assert core == [] and raises == [] and runs == []
            continue
        assert core == [focus.CoreEntry(entry_id=entry, reason="undated")]
        assert raises == [
            focus.EntryRaise(entry_id=entry, route="words", term_id=term, mention="family", word_ids=("w1", "w2"))
        ]
        assert [(r.route, r.status) for r in runs] == [("words", "ran"), ("meaning", "off")], "in the routes' order"


async def test_an_entry_on_a_page_set_aside_is_not_in_the_core_or_the_raises(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    score(admin, world, version)
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'kind' where case_id = %s", (world["case"],)
    )
    admin.execute(
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, term_id, word_ids)"
        " values (%s, %s, %s, 'words', %s, '{w1}')",
        (world["entries"][0], world["case"], version, uuid.uuid4()),
    )
    admin.execute(
        "update app.pages set quarantined = true where id = (select page_id from app.record_entries where id = %s)",
        (world["entries"][0],),
    )
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.core_entries(conn, world["case"]) == []
        assert await focus.entry_raises(conn, world["case"]) == []


@pytest.mark.parametrize("how", [*SET_ASIDE, "suggested copy"])
async def test_only_a_page_a_person_set_aside_leaves_the_reading_order_and_the_core(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    how: SetAside | Literal["suggested copy"],
) -> None:
    """A copy the computer only suggested must still be read: it stays in the core and in its group."""
    version = add_focus_version(admin, world["case"], 1, world["expert"], frozen("words"))
    entry = world["entries"][0]
    score(admin, world, version)
    admin.execute("update app.entry_focus_scores set core = true, core_reason = 'period' where entry_id = %s", (entry,))
    admin.execute(
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, term_id, word_ids)"
        " values (%s, %s, %s, 'words', %s, '{w1}')",
        (entry, world["case"], version, uuid.uuid4()),
    )
    page = admin.execute("select page_id from app.record_entries where id = %s", (entry,)).fetchone()
    assert page is not None
    mark_page(admin, page[0], how, seed.page(world["case"], seed.document(world["case"]), 99))
    async with api_db.request(scope_for(world["expert"])) as conn:
        bands = await focus.entry_bands(conn, world["case"])
        core = await focus.core_entries(conn, world["case"])
        raises = await focus.entry_raises(conn, world["case"])
    left: set[uuid.UUID] = {entry} if how == "suggested copy" else set()
    assert {r.entry_id for r in bands.rows} == left
    assert sum(bands.counts.values()) == len(left)
    assert {c.entry_id for c in core} == left
    assert {r.entry_id for r in raises} == left
