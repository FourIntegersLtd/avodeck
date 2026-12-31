"""Slice B: migration 0239 gives each draw its intended size and the words found during it (decision 0048).

- A draw made before 0239 has no size: it follows the old rule of five. It is not topped up to the new size, its
  answers stand, and a finished one stays finished and on record when a later version draws a hundred.
- The database fixes the size once the draw is made, refuses a must-read core entry added to a draw, and keeps the
  collected words: they only grow, and once applied they are closed.
- Only the named expert writes them (rule 9).
"""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import spot_check_history
from app.core.db import Database
from app.features.reader import focus_spot_check
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def old(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    """A pile of 20 and a draw of five made before the size was stored, every entry answered."""
    expert, assistant, stranger = seed.person(), seed.person(), seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    page = seed.page(case, seed.document(case), 1)
    version = add_focus_version(admin, case, 1, expert)
    pile = [add_entry(admin, case, page, n) for n in range(1, 21)]
    for entry in pile:
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, 'none', 0, '[]')",
            (entry, case, version),
        )
    answers = {str(e): "relevant" if n == 0 else "not_relevant" for n, e in enumerate(pile[:5])}
    row = admin.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, answers, created_by,"
        " answered_at) values (%s, %s, 42, %s, %s, %s, now()) returning id",
        (case, version, pile[:5], json.dumps(answers), expert),
    ).fetchone()
    assert row is not None
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "stranger": stranger,
        "version": version,
        "pile": pile,
        "draw": row[0],
    }


def stored(admin: psycopg.Connection, w: dict[str, Any]) -> Any:
    return admin.execute(
        "select sample_size, entry_ids, answers, answered_at, seed from app.focus_spot_checks where id = %s",
        (w["draw"],),
    ).fetchone()


async def test_a_finished_old_draw_is_untouched_and_not_topped_up(
    api_db: Database, admin: psycopg.Connection, old: dict[str, Any]
) -> None:
    before = stored(admin, old)
    assert before[0] is None
    async with api_db.request(scope_for(old["expert"])) as conn:
        draw = await focus_spot_check.find(conn, old["case"], old["version"])
        assert draw is not None
        kept = await focus_spot_check.keep_drawable(conn, old["case"], draw, old["pile"])
        assert await focus_spot_check.intended_size(conn, old["case"], 1, kept) == 5
    assert kept["entry_ids"] == old["pile"][:5]
    assert stored(admin, old) == before


async def test_an_old_draw_that_lost_an_entry_is_repaired_to_five_not_a_hundred(
    api_db: Database, admin: psycopg.Connection, old: dict[str, Any]
) -> None:
    admin.execute("delete from app.focus_spot_checks where id = %s", (old["draw"],))
    row = admin.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by)"
        " values (%s, %s, 42, %s, %s) returning id",
        (old["case"], old["version"], old["pile"][:5], old["expert"]),
    ).fetchone()
    assert row is not None
    admin.execute("delete from app.record_entries where id = %s", (old["pile"][0],))
    async with api_db.request(scope_for(old["expert"])) as conn:
        draw = await focus_spot_check.find(conn, old["case"], old["version"])
        assert draw is not None
        kept = await focus_spot_check.keep_drawable(conn, old["case"], draw, old["pile"][1:])
    assert len(kept["entry_ids"]) == 5 and set(old["pile"][1:5]) < set(kept["entry_ids"])


async def test_a_new_version_draws_the_new_size_and_the_old_result_stays_on_record(
    api_db: Database, admin: psycopg.Connection, old: dict[str, Any]
) -> None:
    second = add_focus_version(admin, old["case"], 2, old["expert"])
    async with api_db.request(scope_for(old["expert"])) as conn:
        await focus_spot_check.create(conn, old["case"], second, old["expert"], old["pile"])
        draw = await focus_spot_check.find(conn, old["case"], second)
        history = await spot_check_history(conn, old["case"])
    assert draw is not None and draw["sample_size"] == 100 and len(draw["entry_ids"]) == 20
    assert [(h.version, h.done, h.drawn, h.relevant) for h in history] == [(1, True, 5, 1), (2, False, 20, 0)]


async def test_the_size_of_a_draw_is_fixed(admin: psycopg.Connection, old: dict[str, Any]) -> None:
    for size in (5, 100):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute("update app.focus_spot_checks set sample_size = %s where id = %s", (size, old["draw"]))
    second = add_focus_version(admin, old["case"], 2, old["expert"])
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by, sample_size)"
            " values (%s, %s, 1, '{}', %s, 0)",
            (old["case"], second, old["expert"]),
        )


async def test_a_core_entry_cannot_be_added_and_a_drawn_one_that_becomes_core_stays(
    api_db: Database, admin: psycopg.Connection, old: dict[str, Any]
) -> None:
    core, other = old["pile"][10], old["pile"][11]
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'undated' where entry_id = any(%s)",
        ([core, old["pile"][0]],),
    )
    add = "update app.focus_spot_checks set entry_ids = entry_ids || %s::uuid where id = %s"
    with pytest.raises(psycopg.errors.CheckViolation):
        async with api_db.request(scope_for(old["expert"])) as conn:
            await conn.execute(add, (core, old["draw"]))
    async with api_db.request(scope_for(old["expert"])) as conn:
        assert (await conn.execute(add, (other, old["draw"]))).rowcount == 1  # the drawn core entry is still in it
    assert old["pile"][0] in stored(admin, old)[1]


async def test_collected_words_only_grow_and_close_when_applied(admin: psycopg.Connection, old: dict[str, Any]) -> None:
    words = "update app.focus_spot_checks set words = %s where id = %s"
    admin.execute(words, (["ferritin"], old["draw"]))
    admin.execute(words, (["ferritin", "pallor"], old["draw"]))
    for fewer in (["ferritin"], [], ["other", "pallor"]):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(words, (fewer, old["draw"]))
    admin.execute("update app.focus_spot_checks set words_applied_at = now() where id = %s", (old["draw"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(words, (["ferritin", "pallor", "late"], old["draw"]))
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("update app.focus_spot_checks set words_applied_at = null where id = %s", (old["draw"],))


async def test_only_the_named_expert_writes_the_words(
    api_db: Database, admin: psycopg.Connection, old: dict[str, Any]
) -> None:
    for who, changed in (("assistant", 0), ("stranger", 0), ("expert", 1)):
        async with api_db.request(scope_for(old[who])) as conn:
            cur = await conn.execute(
                "update app.focus_spot_checks set words = %s where id = %s", (["ferritin"], old["draw"])
            )
            assert cur.rowcount == changed, who
