"""Slice B: the draw of a spot check may be re-drawn (migration 0234), decision 0039.

When a drawn entry no longer exists or can no longer be read, the named expert's request replaces it, so the stored
`entry_ids` must be changeable. What stays fixed: the seed, the case and version; an answer is never changed or
taken back, and an entry with an answer stays drawn. Only the named expert writes; others cannot.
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

pytestmark = pytest.mark.anyio


async def test_the_named_expert_can_change_the_drawn_ids_and_others_cannot(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    draw = add_draw(admin, world)
    page = admin.execute("select page_id from app.record_entries where id = %s", (world["entries"][0],)).fetchone()
    assert page is not None
    fresh = add_entry(admin, world["case"], page[0], 9)
    # the entry to replace is gone
    admin.execute("delete from app.record_entries where id = %s", (world["entries"][1],))
    new_ids = [world["entries"][0], fresh]
    for person in ("assistant", "viewer", "stranger"):
        async with api_db.request(scope_for(world[person])) as conn:
            cur = await conn.execute("update app.focus_spot_checks set entry_ids = %s where id = %s", (new_ids, draw))
            assert cur.rowcount == 0, person
    async with api_db.request(scope_for(world["expert"])) as conn:
        cur = await conn.execute("update app.focus_spot_checks set entry_ids = %s where id = %s", (new_ids, draw))
        assert cur.rowcount == 1
    row = admin.execute("select entry_ids from app.focus_spot_checks where id = %s", (draw,)).fetchone()
    assert row is not None and list(row[0]) == new_ids


async def test_an_entry_with_an_answer_stays_drawn_and_the_seed_is_fixed(
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    draw = add_draw(admin, world)
    first, second = world["entries"][:2]
    admin.execute(
        "update app.focus_spot_checks set answers = %s where id = %s", (json.dumps({str(first): "relevant"}), draw)
    )
    async with api_db.request(scope_for(world["expert"])) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):  # the answered entry cannot be dropped from the draw
            await conn.execute(
                "update app.focus_spot_checks set entry_ids = %s where id = %s", ([second, uuid.uuid4()], draw)
            )
    with pytest.raises(psycopg.errors.CheckViolation):  # the seed is not changed
        admin.execute("update app.focus_spot_checks set seed = 1 where id = %s", (draw,))
