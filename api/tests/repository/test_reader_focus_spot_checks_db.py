"""Slice B: `focus_spot_checks` (migration 0231) and the action `focus.spot_check` (0232), decision 0039.

- One draw per (case, focus version): the seed, the entries drawn from the `none` pile and, for each, the expert's
  answer (relevant or not), and the expert's own words added during it (0239). No page text (rule 6).
- An answer is set once and never changed; only drawn entries can be answered.
- Case viewers read it; only the named expert (`focus.spot_check`) writes, as themselves.
- Deleting a case leaves no draw.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from app.core.db import Database
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    expert, assistant, viewer, stranger = seed.person(), seed.person(), seed.person(), seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    page = seed.page(case, seed.document(case), 1)
    entries = [add_entry(admin, case, page, n) for n in (1, 2, 3)]
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "entries": entries,
        "version": add_focus_version(admin, case, 1, expert),
    }


def add_draw(admin: psycopg.Connection, w: dict[str, Any], entries: list[uuid.UUID] | None = None) -> uuid.UUID:
    row = admin.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by)"
        " values (%s, %s, 42, %s, %s) returning id",
        (w["case"], w["version"], entries or w["entries"][:2], w["expert"]),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def test_the_table_holds_ids_numbers_answers_and_the_experts_own_words_and_no_page_text(
    admin: psycopg.Connection,
) -> None:
    cols = {
        r[0]: r[1]
        for r in admin.execute(
            "select column_name, data_type from information_schema.columns"
            " where table_schema = 'app' and table_name = 'focus_spot_checks'"
        ).fetchall()
    }
    assert cols == {
        "id": "uuid",
        "case_id": "uuid",
        "focus_version_id": "uuid",
        "seed": "bigint",
        "entry_ids": "ARRAY",
        "answers": "jsonb",
        "created_by": "uuid",
        "created_at": "timestamp with time zone",
        "answered_at": "timestamp with time zone",
        "sample_size": "integer",  # 0239
        "words": "ARRAY",  # 0239: words the expert typed, waiting to be applied together
        "words_applied_at": "timestamp with time zone",
    }


def test_there_is_one_draw_per_focus_version(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    add_draw(admin, world)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_draw(admin, world)


def test_the_version_must_belong_to_the_case(admin: psycopg.Connection, seed: Seed, world: dict[str, Any]) -> None:
    other = seed.case(seed.org(members={world["stranger"]: "owner"}), world["stranger"], status="active")
    foreign = add_focus_version(admin, other, 1, world["stranger"])
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by)"
            " values (%s, %s, 1, '{}', %s)",
            (world["case"], foreign, world["expert"]),
        )


def test_an_answer_is_one_of_two_for_a_drawn_entry_and_is_never_changed(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    draw = add_draw(admin, world)
    first, second = world["entries"][:2]
    with pytest.raises(psycopg.errors.CheckViolation):  # not drawn
        admin.execute(
            "update app.focus_spot_checks set answers = %s where id = %s",
            (json.dumps({str(world["entries"][2]): "relevant"}), draw),
        )
    with pytest.raises(psycopg.errors.CheckViolation):  # not one of the two answers
        admin.execute(
            "update app.focus_spot_checks set answers = %s where id = %s", (json.dumps({str(first): "maybe"}), draw)
        )
    admin.execute(
        "update app.focus_spot_checks set answers = %s where id = %s", (json.dumps({str(first): "relevant"}), draw)
    )
    with pytest.raises(psycopg.errors.CheckViolation):  # an answer is not changed
        admin.execute(
            "update app.focus_spot_checks set answers = %s where id = %s",
            (json.dumps({str(first): "not_relevant"}), draw),
        )
    with pytest.raises(psycopg.errors.CheckViolation):  # nor taken back
        admin.execute("update app.focus_spot_checks set answers = '{}' where id = %s", (draw,))
    both = json.dumps({str(first): "relevant", str(second): "not_relevant"})
    admin.execute("update app.focus_spot_checks set answers = %s, answered_at = now() where id = %s", (both, draw))


def test_it_is_a_case_table_in_the_purge_order(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    assert "focus_spot_checks" in CASE_TABLES and "focus_spot_checks" in PURGE_ORDER
    assert PURGE_ORDER.index("focus_spot_checks") < PURGE_ORDER.index("focus_versions")
    add_draw(admin, world)
    row = admin.execute("select app.case_purge_order()").fetchone()
    assert row is not None and "focus_spot_checks" in row[0]


async def test_only_the_named_expert_writes_and_case_viewers_read(
    api_db: Database, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    draw = add_draw(admin, world)
    for person, seen in (("expert", 1), ("assistant", 1), ("viewer", 1), ("stranger", 0)):
        async with api_db.request(scope_for(world[person])) as conn:
            cur = await conn.execute("select count(*) from app.focus_spot_checks where id = %s", (draw,))
            assert await cur.fetchone() == (seen,), person
    answer = json.dumps({str(world["entries"][0]): "relevant"})
    for person in ("assistant", "viewer", "stranger"):
        async with api_db.request(scope_for(world[person])) as conn:
            cur = await conn.execute("update app.focus_spot_checks set answers = %s where id = %s", (answer, draw))
            assert cur.rowcount == 0, person
    async with api_db.request(scope_for(world["expert"])) as conn:
        cur = await conn.execute("update app.focus_spot_checks set answers = %s where id = %s", (answer, draw))
        assert cur.rowcount == 1


def test_the_action_belongs_to_the_named_expert_alone(admin: psycopg.Connection) -> None:
    for role in ("named_expert", "co_expert", "supervisor", "assistant", "viewer"):
        row = admin.execute(
            "select app.case_action_allowed('focus.spot_check', %s, 'owner', 'team')", (role,)
        ).fetchone()
        assert row == (role == "named_expert",), role
