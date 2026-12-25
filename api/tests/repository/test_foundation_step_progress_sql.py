"""The step bar's counts and the case's current step, as the restricted role (rule 9, N-010).

The same behaviour the HTTP tests check, at the database: no sign-in service needed.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.pipeline import EntryPoint
from app.core.contracts.step_meters import answered_count
from app.core.crypto import CaseCrypto
from app.core.packs import MergedPack, load_library
from app.core.stage import furthest_steps
from app.core.step_progress import meter_counts, step_counts
from tests.support.contracts import add_fact, add_question
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH_ROOT, Combo
from tests.support.seed import Seed
from tests.support.set_aside import SET_ASIDE, mark_page

pytestmark = pytest.mark.anyio


def steps_of(combo: Combo) -> list[dict[str, Any]]:
    return list(combo.raw("case-type", "workflow.yaml")["steps"])


def step_with(combo: Combo, meter: str) -> str:
    return str(next(s["key"] for s in steps_of(combo) if meter in s.get("meters", [])))


def case_for(seed: Seed, combo: Combo) -> tuple[uuid.UUID, uuid.UUID]:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    return expert, seed.case(org, expert, status="active", packs=combo.case_row())


async def as_person(api_dsn: str, person: uuid.UUID) -> psycopg.AsyncConnection:
    conn = await psycopg.AsyncConnection.connect(api_dsn)
    await conn.execute("select set_config('app.person_id', %s, true)", (str(person),))
    return conn


async def counted(
    api_dsn: str, person: uuid.UUID, case: uuid.UUID, combo: Combo, *, prepared: bool = True
) -> dict[str, dict[str, Any]]:
    async with await as_person(api_dsn, person) as conn:
        got = await step_counts(conn, case, steps_of(combo), prepared=prepared, answered=(2, 2))
    return {s["key"]: s for s in got}


def decide_any_facts(admin: psycopg.Connection, combo: Combo, step: str, case: uuid.UUID, page: uuid.UUID) -> None:
    """A pack may decide facts in its reading step (the fixture packs do): that step is finished only then."""
    meters = next(s.get("meters", []) for s in combo.raw("case-type", "workflow.yaml")["steps"] if s["key"] == step)
    if "facts_decided" in meters:
        add_fact(admin, case, page, status="verified")


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_counts_only_what_is_known(api_dsn: str, seed: Seed, admin: psycopg.Connection, combo: Combo) -> None:
    expert, case = case_for(seed, combo)
    empty = await counted(api_dsn, expert, case, combo)
    prepare = empty[step_with(combo, "questions_confirmed")]
    assert (prepare["total"], prepare["percent"], prepare["finished"]) == (0, None, False)

    add_question(admin, case, number=1, status="confirmed")
    got = await counted(api_dsn, expert, case, combo)
    assert got[step_with(combo, "questions_confirmed")]["finished"] is True
    write = got[step_with(combo, "report_stages")]
    assert (write["done"], write["total"], write["finished"]) == (2, 2, False)

    unprepared = await counted(api_dsn, expert, case, combo, prepared=False)
    assert {(s["done"], s["total"], s["finished"]) for s in unprepared.values()} == {(None, None, False)}


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_the_furthest_step_with_work(api_dsn: str, seed: Seed, admin: psycopg.Connection, combo: Combo) -> None:
    expert, case = case_for(seed, combo)
    keys = [str(s["key"]) for s in steps_of(combo)]
    jurisdiction, case_type, specialty = admin.execute(
        "select jurisdiction, case_type, specialty from app.cases where id = %s", (case,)
    ).fetchone()  # type: ignore[misc]
    row = {"id": case, "status": "active", "jurisdiction": jurisdiction, "case_type": case_type, "specialty": specialty}
    packs = load_library(LAUNCH_ROOT, FIXTURE_ROOT)

    async def furthest() -> str | None:
        async with await as_person(api_dsn, expert) as conn:
            return (await furthest_steps(conn, packs, [row])).get(case)

    assert await furthest() is None  # no work yet

    page = seed.page(case, seed.document(case), 1)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (case, page, expert),
    )
    decide_any_facts(admin, combo, step_with(combo, "pages_read"), case, page)
    assert await furthest() == keys[keys.index(step_with(combo, "pages_read")) + 1]

    admin.execute(
        "insert into app.report_versions (case_id, version_no, type, display_name) values (%s, 1, 'initial', 'r')",
        (case,),
    )
    assert await furthest() == step_with(combo, "report_stages")


async def test_pages_set_aside_are_not_left_to_read_but_a_suggested_copy_is(
    api_dsn: str, seed: Seed, admin: psycopg.Connection
) -> None:
    combo = BOTH[0]
    expert, case = case_for(seed, combo)
    document = seed.document(case)
    kept, suggested, read_copy, *aside = (seed.page(case, document, n) for n in range(1, 4 + len(SET_ASIDE)))
    for page, how in zip(aside, SET_ASIDE, strict=True):
        mark_page(admin, page, how, kept)
    mark_page(admin, read_copy, "confirmed copy", kept)
    mark_page(admin, suggested, "suggested copy", kept)

    def read(page: uuid.UUID) -> None:
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
            (case, page, expert),
        )

    async def pages_read() -> tuple[int, int]:
        async with await as_person(api_dsn, expert) as conn:
            return (await meter_counts(conn, case, ["pages_read"]))["pages_read"]

    read(kept)
    read(read_copy)
    assert await pages_read() == (1, 2), "only the page and the copy nobody has confirmed are there to read"
    read(suggested)
    assert await pages_read() == (2, 2)


def withdraw(admin: psycopg.Connection, fact: uuid.UUID, reason: str) -> None:
    """The system takes a suggestion back (a duplicate, a page read again): stored as rejected, by nobody."""
    admin.execute("update app.facts set status = 'rejected', withdrawn_reason = %s where id = %s", (reason, fact))


async def facts_decided(api_dsn: str, expert: uuid.UUID, case: uuid.UUID) -> tuple[int, int]:
    async with await as_person(api_dsn, expert) as conn:
        return (await meter_counts(conn, case, ["facts_decided"]))["facts_decided"]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_a_fact_the_system_withdrew_is_not_the_experts_progress(
    api_dsn: str, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    """WRONG-013: facts withdrawn as duplicates made the step say 49% with hardly a page read."""
    expert, case = case_for(seed, combo)
    page = seed.page(case, seed.document(case), 1)
    for reason in ("reread", "replaced", "split", "duplicate"):
        withdraw(admin, add_fact(admin, case, page), reason)
    assert await facts_decided(api_dsn, expert, case) == (0, 0)
    step = step_with(combo, "facts_decided")
    assert (await counted(api_dsn, expert, case, combo))[step]["finished"] is False

    jurisdiction, case_type, specialty = admin.execute(
        "select jurisdiction, case_type, specialty from app.cases where id = %s", (case,)
    ).fetchone()  # type: ignore[misc]
    row = {"id": case, "status": "active", "jurisdiction": jurisdiction, "case_type": case_type, "specialty": specialty}
    async with await as_person(api_dsn, expert) as conn:
        reached = await furthest_steps(conn, load_library(LAUNCH_ROOT, FIXTURE_ROOT), [row])
    assert case not in reached, "nobody has done any work, so the case has not moved on"

    for status in ("suggested", "verified", "edited", "rejected"):
        add_fact(admin, case, page, status=status)
    assert await facts_decided(api_dsn, expert, case) == (3, 4), "the expert's own Not right is a decision"


async def test_facts_on_pages_set_aside_are_not_counted(api_dsn: str, seed: Seed, admin: psycopg.Connection) -> None:
    """Setting a page aside rejects its facts, and a confirmed copy shows none: neither is there to decide."""
    expert, case = case_for(seed, BOTH[0])
    document = seed.document(case)
    kept, *aside = (seed.page(case, document, n) for n in range(1, 2 + len(SET_ASIDE)))
    add_fact(admin, case, kept, status="verified")
    add_fact(admin, case, kept)
    for page, how in zip(aside, SET_ASIDE, strict=True):
        add_fact(admin, case, page, status="rejected")
        add_fact(admin, case, page)
        mark_page(admin, page, how, kept)
    assert await facts_decided(api_dsn, expert, case) == (1, 2)


class _Steps:
    """A workflow whose writing step counts only answered questions, then one more step."""

    def combine(self, *_codes: str) -> _Steps:
        return self

    def workflow_steps(self) -> list[dict[str, Any]]:
        return [{"key": "first"}, {"key": "answering", "meters": ["questions_with_opinion"]}, {"key": "after"}]


@pytest.mark.parametrize(("answered", "expected"), [((0, 1), "answering"), ((1, 1), "after")])
async def test_a_step_of_answers_is_finished_by_the_writing_rule_not_by_a_saved_opinion(
    api_dsn: str, seed: Seed, admin: psycopg.Connection, answered: tuple[int, int], expected: str
) -> None:
    combo = BOTH[0]
    expert, case = case_for(seed, combo)
    question = add_question(admin, case, number=1, status="confirmed")
    admin.execute("insert into app.opinions (question_id, case_id, body) values (%s, %s, %s)", (question, case, b"x"))
    crypto = object()
    asked: list[tuple[object, uuid.UUID]] = []

    async def writing_rule(
        conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
    ) -> tuple[int, int]:
        asked.append((crypto, case_id))
        return answered

    row = {"id": case, "status": "active", "jurisdiction": "-", "case_type": "-", "specialty": "-"}
    with answered_count.override(writing_rule):
        async with await as_person(api_dsn, expert) as conn:
            got = await furthest_steps(conn, _Steps(), [row], crypto=crypto)  # type: ignore[arg-type]
    assert got.get(case) == expected
    assert asked == [(crypto, case)]


def test_an_entry_point_says_whether_a_slice_has_filled_it() -> None:
    empty: EntryPoint[Any] = EntryPoint("nothing_yet")
    assert empty.registered is False
    with empty.override(print):
        assert empty.registered is True
