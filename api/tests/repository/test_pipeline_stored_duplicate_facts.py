"""Slice A: a fact stored twice before answers were stored without repeats is withdrawn once (FR-22, migration 0162).

The same fact is the same kind, value, words on the page, date and details, as in `test_pipeline_facts_once.py`. One
stays: the one the expert checked, else the oldest. Only a suggestion nobody acted on and nothing refers to is
withdrawn, never deleted. Values are made up.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.support.contracts import add_question, add_report_version
from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
SAME: dict[str, Any] = {
    "kind": "zz_visit",
    "fields": {"zz_who": "Zz One"},
    "value": "Zz Review",
    "word_ids": ["w1", "w2"],
    "event_date": dt.date(2020, 2, 3),
    "date_basis": "printed",
    "status": "suggested",
}


@dataclass
class World:
    admin: psycopg.Connection
    expert: uuid.UUID
    case: uuid.UUID
    document: uuid.UUID
    page: uuid.UUID
    ages: list[uuid.UUID] = field(default_factory=list)

    def fact(self, **other: Any) -> uuid.UUID:
        """A stored fact, newer than the ones before it."""
        page = other.pop("page", self.page)
        made = insert_fact(self.admin, self.case, page, **(SAME | other))
        self.ages.append(made)
        self.admin.execute(
            "update app.facts set created_at = timestamptz '2026-01-01' + %s * interval '1 day' where id = %s",
            (len(self.ages), made),
        )
        return made

    def migrate(self) -> None:
        for script in scripts():
            self.admin.execute(script.read_text())

    def rows(self) -> dict[uuid.UUID, tuple[Any, ...]]:
        found = self.admin.execute(
            "select id, status, withdrawn_reason, version, value, fields, word_ids, event_date"
            " from app.facts where case_id = %s",
            (self.case,),
        )
        return {r[0]: tuple(r[1:]) for r in found}

    def withdrawn(self) -> set[uuid.UUID]:
        return {i for i, r in self.rows().items() if r[:2] == ("rejected", "duplicate")}


def scripts() -> tuple[Path, Path]:
    """The one that allows the reason, then the one that withdraws."""
    (reason,), (repair,) = (tuple(MIGRATIONS.glob(f"{n}_pipeline_*.sql")) for n in ("0161", "0162"))
    return reason, repair


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed) -> World:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    document = seed.document(case)
    return World(admin, expert, case, document, seed.page(case, document, 1))


def test_the_oldest_stays_and_the_others_are_withdrawn_not_deleted(world: World) -> None:
    oldest = world.fact()
    others = {world.fact(value="zz  review"), world.fact(word_ids=["w2", "w1"], fields=SAME["fields"] | {"zz_b": ""})}
    before = world.rows()
    world.migrate()
    after = world.rows()
    assert after[oldest] == before[oldest]
    assert world.withdrawn() == others
    assert all(after[i][3:] == before[i][3:] for i in others), "what was found stays on the row"


@pytest.mark.parametrize("status", ["verified", "edited"])
def test_the_one_the_expert_checked_stays_even_when_newer(world: World, status: str) -> None:
    first, checked, last = world.fact(), world.fact(status=status), world.fact()
    before = world.rows()
    world.migrate()
    assert world.rows()[checked] == before[checked]
    assert world.withdrawn() == {first, last}


def test_two_checked_facts_both_stay(world: World) -> None:
    for status in ("verified", "edited", "verified"):
        world.fact(status=status)
    before = world.rows()
    world.migrate()
    assert world.rows() == before


@pytest.mark.parametrize(
    "other",
    [
        {"kind": "zz_other"},
        {"value": "Zz Recall"},
        {"word_ids": ["w8", "w9"]},
        {"word_ids": ["w1", "w2", "w3"]},
        {"event_date": dt.date(2020, 2, 4)},
        {"event_date": None, "date_basis": None},
        {"date_basis": "inferred"},
        {"fields": {"zz_who": "Zz Two"}},
        {"fields": {}},
    ],
)
def test_a_fact_that_differs_in_anything_stays(world: World, other: dict[str, Any]) -> None:
    world.fact()
    world.fact(**other)
    before = world.rows()
    world.migrate()
    assert world.rows() == before


def test_the_same_fact_on_another_page_or_one_the_expert_rejected_changes_nothing(world: World, seed: Seed) -> None:
    world.fact(status="rejected")
    world.fact()
    world.fact(page=seed.page(world.case, world.document, 2))
    before = world.rows()
    world.migrate()
    assert world.rows() == before


def _acted_on(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.fact_verifications (case_id, fact_id, person_id, action) values (%s, %s, %s, 'undo')",
        (w.case, fact, w.expert),
    )


def _flagged(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'points', %s)",
        (w.case, fact, w.expert),
    )


def _noted(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.consultation_notes (case_id, fact_id, body, person_id) values (%s, %s, 'zz', %s)",
        (w.case, fact, w.expert),
    )


def _cited_in_an_opinion(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.opinions (case_id, question_id, body, citation_refs) values (%s, %s, %s, %s)",
        (w.case, add_question(w.admin, w.case, status="confirmed"), b"x", Jsonb([{"fact_id": str(fact)}])),
    )


def _cited_in_a_report(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.report_section_texts (case_id, section, body, citation_refs) values (%s, 'zz', %s, %s)",
        (w.case, b"x", Jsonb([{"fact_id": str(fact)}])),
    )


def _spot_checked(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.spot_checks (case_id, report_version_id, reviewer_email, fact_ids, token_hash, expires_at,"
        " created_by) values (%s, %s, 'zz@example.test', %s, %s, now() + interval '1 day', %s)",
        (w.case, add_report_version(w.admin, w.case), [fact], uuid.uuid4().hex * 2, w.expert),
    )


def _commented(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.comments (case_id, target_kind, target_id, body, author_id) values (%s, 'fact', %s, 'zz', %s)",
        (w.case, str(fact), w.expert),
    )


def _in_the_record_of_who_did_what(w: World, fact: uuid.UUID) -> None:
    w.admin.execute(
        "insert into app.audit_log (case_id, person_id, action, target) values (%s, %s, 'fact.flag_removed', %s)",
        (w.case, w.expert, f"fact:{fact}"),
    )


@pytest.mark.parametrize(
    "refer",
    [
        _acted_on,
        _flagged,
        _noted,
        _cited_in_an_opinion,
        _cited_in_a_report,
        _spot_checked,
        _commented,
        _in_the_record_of_who_did_what,
    ],
    ids=lambda f: f.__name__.strip("_"),
)
def test_a_fact_that_was_acted_on_or_is_referred_to_stays(
    world: World, refer: Callable[[World, uuid.UUID], None]
) -> None:
    world.fact()
    used, spare = world.fact(), world.fact()
    refer(world, used)
    before = world.rows()
    world.migrate()
    assert world.rows()[used] == before[used]
    assert world.withdrawn() == {spare}, "control: the one nobody used is withdrawn"


def test_a_comment_on_something_else_keeps_no_fact(world: World) -> None:
    world.fact()
    spare = world.fact()
    world.admin.execute(
        "insert into app.comments (case_id, target_kind, target_id, body, author_id)"
        " values (%s, 'page', %s, 'zz', %s), (%s, 'paragraph', 'zz-1', 'zz', %s)",
        (world.case, str(world.page), world.expert, world.case, world.expert),
    )
    world.migrate()
    assert world.withdrawn() == {spare}


def test_the_long_look_for_references_does_not_hold_the_table_of_facts(world: World) -> None:
    """A change to the table's rules locks every reader out until it commits, so it is a migration of its own."""
    world.fact()
    world.fact()
    world.migrate()
    _, repair = scripts()
    with world.admin.transaction():
        world.admin.execute(repair.read_text())
        held = world.admin.execute(
            "select mode from pg_locks where relation = 'app.facts'::regclass and pid = pg_backend_pid()"
        ).fetchall()
    assert held and "AccessExclusiveLock" not in {m for (m,) in held}


def test_running_it_twice_changes_nothing_more(world: World) -> None:
    world.fact()
    world.fact(status="verified")
    world.fact()
    world.migrate()
    once = world.rows()
    world.migrate()
    assert world.rows() == once


def test_only_the_known_reasons_are_taken(world: World) -> None:
    made = world.fact(status="rejected")
    world.admin.execute("update app.facts set withdrawn_reason = 'duplicate' where id = %s", (made,))
    with pytest.raises(psycopg.errors.CheckViolation):
        world.admin.execute("update app.facts set withdrawn_reason = 'zz' where id = %s", (made,))
