"""Slice B: the database holds the spot check's invariant itself (migration 0234), decision 0039.

The API role may change `entry_ids` only to repair a draw, so it cannot make the spot check count as done by dropping
entries still to be answered: an unanswered entry on a page that can be read stays drawn, and an id added to the draw
is an entry of this case that is not sorted into another pile. The check cannot be fooled by row-level security
hiding rows, because the function runs as definer with a pinned search path.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from tests.repository.test_pipeline_record_entries import add_entry
from tests.repository.test_reader_focus_spot_checks_db import add_draw, world  # noqa: F401
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

SET_IDS = "update app.focus_spot_checks set entry_ids = %s where id = %s"


async def expert_sets(api_db: Database, w: dict[str, Any], draw: uuid.UUID, ids: list[uuid.UUID]) -> int:
    async with api_db.request(scope_for(w["expert"])) as conn:
        cur = await conn.execute(SET_IDS, (ids, draw))
        return cur.rowcount


def score(admin: psycopg.Connection, w: dict[str, Any], entry: uuid.UUID, band: str) -> None:
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, %s, 0, '[]')",
        (entry, w["case"], w["version"], band),
    )


def page_of(admin: psycopg.Connection, entry: uuid.UUID) -> uuid.UUID:
    row = admin.execute("select page_id from app.record_entries where id = %s", (entry,)).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def test_an_unanswered_entry_that_can_still_be_read_cannot_be_dropped(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first, second = world["entries"][:2]
    draw = add_draw(admin, world, [first, second])
    admin.execute(
        "update app.focus_spot_checks set answers = %s where id = %s", (json.dumps({str(first): "relevant"}), draw)
    )
    for kept in ([first], []):  # only the answered id, nothing at all
        with pytest.raises(psycopg.errors.CheckViolation):
            await expert_sets(api_db, world, draw, kept)
    row = admin.execute("select entry_ids from app.focus_spot_checks where id = %s", (draw,)).fetchone()
    assert row is not None and list(row[0]) == [first, second]


async def test_an_entry_that_is_gone_or_set_aside_can_be_dropped(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first, second = world["entries"][:2]
    draw = add_draw(admin, world, [first, second])
    admin.execute("delete from app.record_entries where id = %s", (second,))
    assert await expert_sets(api_db, world, draw, [first]) == 1  # the shrink of a draw whose entry is gone
    admin.execute("update app.pages set quarantined = true where id = %s", (page_of(admin, first),))
    assert await expert_sets(api_db, world, draw, []) == 1  # the page is set aside: the draw may be empty


async def test_an_id_that_is_not_an_entry_of_this_case_cannot_be_added(
    api_db: Database,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first, second = world["entries"][:2]
    draw = add_draw(admin, world, [first, second])
    other = seed.case(seed.org(members={world["stranger"]: "owner"}), world["stranger"], status="active")
    foreign = add_entry(admin, other, seed.page(other, seed.document(other), 1), 1)
    admin.execute("delete from app.record_entries where id = %s", (second,))
    for bad in (uuid.uuid4(), foreign):
        with pytest.raises(psycopg.errors.CheckViolation):
            await expert_sets(api_db, world, draw, [first, bad])


async def test_an_entry_sorted_into_another_pile_cannot_be_added_and_one_of_the_not_matched_pile_can(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    first, second, third = world["entries"]
    draw = add_draw(admin, world, [first, second])
    admin.execute("delete from app.record_entries where id = %s", (second,))
    score(admin, world, third, "match")
    with pytest.raises(psycopg.errors.CheckViolation):
        await expert_sets(api_db, world, draw, [first, third])
    admin.execute("update app.entry_focus_scores set band = 'none' where entry_id = %s", (third,))
    assert await expert_sets(api_db, world, draw, [first, third]) == 1  # the legitimate repair


async def test_the_guard_runs_as_definer_with_a_pinned_search_path(admin: psycopg.Connection) -> None:
    row = admin.execute(
        "select prosecdef, proconfig from pg_proc where proname = 'focus_spot_checks_guard'"
        " and pronamespace = 'app'::regnamespace"
    ).fetchone()
    assert row is not None and row[0] is True
    assert any(str(c).startswith("search_path=") for c in row[1])
