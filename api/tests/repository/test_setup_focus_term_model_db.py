"""`app.focus_terms` after migration 0386 (P3a): one row per issue, topic and word; the pack's attributes never
change after insert; the expert's own words are weak. Made-up words only."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from app.core.db import Database
from app.core.packs import load_library
from app.features.setup import focus
from app.features.setup.routes_focus import _TERM, _term, _with_offered
from tests.support.db import scope_for
from tests.support.focus import add_focus_issue
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
WORDING = "Whether zzalpha and zzbeta"
COLUMNS = {"auto", "strength", "strength_conditions", "guards", "enabled_by_expert"}


@pytest.fixture
def case_issue(admin: psycopg.Connection, seed: Seed) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert, packs=FIXTURE.case_row())
    return expert, case, add_focus_issue(admin, case, origin="expert", text=WORDING)


def insert(
    admin: psycopg.Connection, case: uuid.UUID, issue: uuid.UUID, word: str, topic: str | None = None, **extra: Any
) -> uuid.UUID:
    term = uuid.UUID(str(extra.pop("id", uuid.uuid4())))
    row = {
        "id": term,
        "case_id": case,
        "issue_id": issue,
        "term": word,
        "origin": "pack" if topic else "expert",
        "pack_topic_key": topic,
        **extra,
    }
    if topic is None:
        row["status"] = "accepted"
    names = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    admin.execute(f"insert into app.focus_terms ({names}) values ({marks})", list(row.values()))  # noqa: S608
    return term


def attributes(admin: psycopg.Connection, term: uuid.UUID) -> tuple[Any, ...]:
    row = admin.execute(
        "select strength, auto, guards, strength_conditions, enabled_by_expert from app.focus_terms where id = %s",
        (term,),
    ).fetchone()
    assert row is not None
    return row


def count(admin: psycopg.Connection, issue: uuid.UUID) -> int:
    row = admin.execute("select count(*) from app.focus_terms where issue_id = %s", (issue,)).fetchone()
    assert row is not None
    return int(row[0])


def test_same_word_under_two_topics_is_two_rows(admin: psycopg.Connection, case_issue: Any) -> None:
    _, case, issue = case_issue
    insert(admin, case, issue, "zzword", "zz_one")
    insert(admin, case, issue, "ZZword", "zz_two")
    assert count(admin, issue) == 2


def test_same_word_same_topic_twice_is_one_row(admin: psycopg.Connection, case_issue: Any) -> None:
    _, case, issue = case_issue
    for topic in ("zz_one", None):
        insert(admin, case, issue, "zzword", topic)
        with pytest.raises(psycopg.errors.UniqueViolation):
            insert(admin, case, issue, "ZZWORD", topic)
    assert count(admin, issue) == 2


def test_strength_outside_the_three_values_is_refused(admin: psycopg.Connection, case_issue: Any) -> None:
    _, case, issue = case_issue
    with pytest.raises(psycopg.errors.CheckViolation):
        insert(admin, case, issue, "zzword", "zz_one", strength="huge")
    for column in ("guards", "strength_conditions"):
        with pytest.raises(psycopg.errors.CheckViolation):
            insert(admin, case, issue, "zzword", "zz_one", **{column: "[]"})
    assert attributes(admin, insert(admin, case, issue, "zzword", "zz_one")) == ("moderate", False, {}, {}, False)


def test_pack_attributes_cannot_change_after_insert(admin: psycopg.Connection, case_issue: Any) -> None:
    _, case, issue = case_issue
    term = insert(admin, case, issue, "zzword", "zz_one", strength="weak")
    for change in (
        "strength = 'strong'",
        "auto = true",
        "guards = '{\"exact_only\": true}'",
        'strength_conditions = \'{"requires_kind": ["zz"]}\'',
        "pack_topic_key = 'zz_two'",
    ):
        with pytest.raises(psycopg.Error):
            admin.execute(f"update app.focus_terms set {change} where id = %s", (term,))  # noqa: S608
    assert attributes(admin, term) == ("weak", False, {}, {}, False)


def test_expert_row_is_weak_not_auto_with_no_guards_and_anything_else_is_refused(
    admin: psycopg.Connection, case_issue: Any
) -> None:
    _, case, issue = case_issue
    assert attributes(admin, insert(admin, case, issue, "zzword")) == ("weak", False, {}, {}, True)
    for extra in (
        {"strength": "moderate"},
        {"strength": "strong"},
        {"auto": True},
        {"guards": '{"exact_only": true}'},
        {"strength_conditions": '{"requires_kind": ["zz"]}'},
    ):
        with pytest.raises(psycopg.Error):
            insert(admin, case, issue, "zzother", **extra)
    assert count(admin, issue) == 1


def test_enabled_by_expert_follows_the_tick_and_only_the_tick(admin: psycopg.Connection, case_issue: Any) -> None:
    _, case, issue = case_issue
    term = insert(admin, case, issue, "zzword", "zz_one", strength="weak")
    for change, enabled in (
        ("status = 'accepted'", True),
        ("chosen = 'ticked'", True),
        ("status = 'removed'", False),
        ("retired = true", False),
        ("status = 'accepted'", True),
    ):
        admin.execute(f"update app.focus_terms set {change} where id = %s", (term,))  # noqa: S608
        assert attributes(admin, term) == ("weak", False, {}, {}, enabled), change
    with pytest.raises(psycopg.Error):
        admin.execute("update app.focus_terms set enabled_by_expert = false where id = %s", (term,))


async def test_row_stored_under_the_old_id_is_still_paired_with_its_offered_word(
    api_db: Database, admin: psycopg.Connection, case_issue: Any
) -> None:
    expert, case, issue = case_issue
    pack = load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*FIXTURE.codes)
    old = uuid.uuid5(issue, "zzshared")
    insert(admin, case, issue, "zzshared", "zz_alpha_topic", id=old)
    async with api_db.request(scope_for(expert)) as conn:
        await focus.add_pack_terms(conn, case, issue, pack, WORDING)
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(f"{_TERM} where case_id = %s", (case,))  # noqa: S608
            stored = [_term(row) for row in await cur.fetchall()]
    row = {"id": issue, "status": "confirmed", "confirmed_text": None, "text_verbatim": WORDING}
    shared = [(t.topic_key, t.id) for t in _with_offered(row, stored, pack) if t.term == "zzshared"]
    assert [k for k, _ in shared] == ["zz_alpha_topic", "zz_beta_topic"]
    assert shared[0][1] == old and shared[1][1] != old


def test_down_migration_restores_the_old_index_and_drops_the_columns(
    admin: psycopg.Connection, case_issue: Any
) -> None:
    _, case, issue = case_issue
    insert(admin, case, issue, "zzword", "zz_one")
    insert(admin, case, issue, "zzword", "zz_two")
    down = (MIGRATIONS / "down" / "0386_setup_focus_term_model.sql").read_text()
    up = (MIGRATIONS / "0386_setup_focus_term_model.sql").read_text()
    columns = "select column_name from information_schema.columns where table_schema = 'app' and table_name = %s"
    indexes = "select indexname from pg_indexes where schemaname = 'app' and tablename = 'focus_terms'"
    with admin.transaction(force_rollback=True):
        admin.execute(down)
        assert not COLUMNS & {r[0] for r in admin.execute(columns, ("focus_terms",)).fetchall()}
        names = {r[0] for r in admin.execute(indexes).fetchall()}
        assert "focus_terms_issue_term" in names and "focus_terms_issue_topic_term" not in names
        assert count(admin, issue) == 1
        admin.execute(up)
        admin.execute(up)  # safe to run again
        assert COLUMNS <= {r[0] for r in admin.execute(columns, ("focus_terms",)).fetchall()}


def test_up_migration_makes_the_experts_earlier_words_weak_without_moving_their_version(
    admin: psycopg.Connection, case_issue: Any
) -> None:
    _, case, issue = case_issue
    own, theirs = insert(admin, case, issue, "zzmine"), insert(admin, case, issue, "zzword", "zz_one")
    with admin.transaction(force_rollback=True):
        admin.execute((MIGRATIONS / "down" / "0386_setup_focus_term_model.sql").read_text())
        admin.execute((MIGRATIONS / "0386_setup_focus_term_model.sql").read_text())
        found = admin.execute(
            "select id, strength, version from app.focus_terms where issue_id = %s", (issue,)
        ).fetchall()
        assert set(found) == {(own, "weak", 1), (theirs, "moderate", 1)}
