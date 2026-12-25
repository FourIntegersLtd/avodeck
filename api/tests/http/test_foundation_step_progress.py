"""GET /v1/cases/{case_id}/steps/progress: one entry per pack step with done, total and percent.

What each step counts is named by the pack step's `meters`, so the same code serves any pack (rule 11).
Run under the launch and the fixture packs.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from psycopg import AsyncConnection

from app.core.contracts.step_meters import answered_count
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.packs import MergedPack
from tests.support.contracts import add_fact, add_question
from tests.support.db import ClientFor
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def case_key(app: FastAPI) -> None:
    """The writing count reads sealed opinions; the live app gets its key at start-up, which tests do not run."""
    app.state.crypto = CaseCrypto(LocalKeyProvider.generate())


def step_with(combo: Combo, meter: str) -> str:
    steps = combo.raw("case-type", "workflow.yaml")["steps"]
    return str(next(s["key"] for s in steps if meter in s.get("meters", [])))


async def progress(client_for: ClientFor, person: uuid.UUID, case: uuid.UUID) -> dict[str, dict[str, Any]]:
    resp = await (await client_for(person)).get(f"/v1/cases/{case}/steps/progress")
    assert resp.status_code == 200, resp.text
    return {s["key"]: s for s in resp.json()["steps"]}


def case_for(seed: Seed, combo: Combo, status: str = "active") -> tuple[uuid.UUID, uuid.UUID]:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status=status, packs=combo.case_row())
    return expert, case


def decide_any_facts(admin: psycopg.Connection, combo: Combo, step: str, case: uuid.UUID, page: uuid.UUID) -> None:
    """A pack may decide facts in its reading step (the fixture packs do): that step is finished only then."""
    meters = next(s.get("meters", []) for s in combo.raw("case-type", "workflow.yaml")["steps"] if s["key"] == step)
    if "facts_decided" in meters:
        add_fact(admin, case, page, status="verified")


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_one_entry_per_pack_step_and_nothing_to_count_is_null(
    client_for: ClientFor, seed: Seed, combo: Combo
) -> None:
    expert, case = case_for(seed, combo)
    got = await progress(client_for, expert, case)
    steps = combo.raw("case-type", "workflow.yaml")["steps"]
    assert list(got) == [s["key"] for s in steps]
    for step in steps:
        if not step.get("meters"):
            assert got[step["key"]] == {
                "key": step["key"],
                "done": None,
                "total": None,
                "percent": None,
                "finished": False,
            }
    # a new case has nothing to count yet: a total of 0 has no percent
    reading = got[step_with(combo, "pages_read")]
    assert (reading["done"], reading["total"], reading["percent"]) == (0, 0, None)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_reading_counts_pages_read_of_pages_not_quarantined(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    expert, case = case_for(seed, combo)
    doc = seed.document(case)
    pages = [seed.page(case, doc, n) for n in range(1, 5)]
    admin.execute("update app.pages set quarantined = true, quarantine_reason = 'x' where id = %s", (pages[3],))
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (case, pages[0], expert),
    )
    admin.commit()
    reading = (await progress(client_for, expert, case))[step_with(combo, "pages_read")]
    assert (reading["done"], reading["total"], reading["percent"]) == (1, 3, 33)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_questions_and_report_stages_are_counted(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    expert, case = case_for(seed, combo)
    for n in (1, 2):
        admin.execute(
            "insert into app.questions (case_id, number, text_verbatim, kind) values (%s, %s, 'q', 'x')", (case, n)
        )
    admin.execute("update app.questions set status = 'confirmed' where case_id = %s and number = 1", (case,))
    admin.execute(
        "insert into app.report_versions (case_id, version_no, type, display_name) values (%s, 1, 'initial', 'r')",
        (case,),
    )
    admin.commit()
    got = await progress(client_for, expert, case)
    prepare = got[step_with(combo, "questions_confirmed")]
    assert (prepare["done"], prepare["total"], prepare["percent"]) == (1, 2, 50)
    write = got[step_with(combo, "report_stages")]
    # N-010: the writing step counts questions answered only, the same count Your opinion shows; the report's
    # stages decide the tick and never change the numbers
    assert (write["done"], write["total"], write["percent"], write["finished"]) == (0, 1, 0, False)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_the_writing_step_has_no_count_until_there_is_a_question(
    client_for: ClientFor, seed: Seed, combo: Combo
) -> None:
    """N-010: a case with no letter never says "0 of 4"."""
    expert, case = case_for(seed, combo)
    write = (await progress(client_for, expert, case))[step_with(combo, "report_stages")]
    assert (write["done"], write["total"], write["percent"], write["finished"]) == (0, 0, None, False)


@pytest.mark.parametrize("status", ["draft", "processing"])
@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_no_step_has_a_count_or_a_tick_until_the_case_is_prepared(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo, status: str
) -> None:
    """N-010: "Prepare 2 of 2" with a tick became "2 of 5": while setting up, no total is known yet."""
    expert, case = case_for(seed, combo, status)
    add_question(admin, case, number=1, status="confirmed")
    got = await progress(client_for, expert, case)
    assert {(s["done"], s["total"], s["finished"]) for s in got.values()} == {(None, None, False)}


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_the_writing_count_is_the_one_your_opinion_shows(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    """One source: the writing slice's own rule for "answered" (N-041) fills the step bar."""
    expert, case = case_for(seed, combo)
    for n in (1, 2):
        add_question(admin, case, number=n, status="confirmed")
    client = await client_for(expert)
    write_step = step_with(combo, "questions_with_opinion")

    async def two_answered(
        conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack
    ) -> tuple[int, int]:
        return 2, 2

    with answered_count.override(two_answered):
        got = (await progress(client_for, expert, case))[write_step]
    # every question answered, but no report yet: counted, not ticked
    assert (got["done"], got["total"], got["finished"]) == (2, 2, False)

    real = (await client.get(f"/v1/cases/{case}/write-progress")).json()
    bar = (await progress(client_for, expert, case))[write_step]
    assert (bar["done"], bar["total"]) == (real["answered"], real["total"]) == (0, 2)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_a_step_is_finished_only_when_all_of_it_is(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    expert, case = case_for(seed, combo)
    add_question(admin, case, number=1, status="confirmed")
    got = await progress(client_for, expert, case)
    assert got[step_with(combo, "questions_confirmed")]["finished"] is True
    assert got[step_with(combo, "pages_read")]["finished"] is False


async def stage_of(client_for: ClientFor, person: uuid.UUID, case: uuid.UUID) -> str:
    resp = await (await client_for(person)).get(f"/v1/cases/{case}")
    assert resp.status_code == 200, resp.text
    card = (await (await client_for(person)).get("/v1/today")).json()["cases"]
    assert [c["stage"] for c in card] == [resp.json()["stage"]], "Today and the case itself must agree"
    return str(resp.json()["stage"])


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_the_case_is_at_the_furthest_step_with_work_outstanding(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, combo: Combo
) -> None:
    """N-010: a case at the final check is not "Read" on Today and Your cases."""
    expert, case = case_for(seed, combo)
    keys = [s["key"] for s in combo.raw("case-type", "workflow.yaml")["steps"]]
    reading = step_with(combo, "pages_read")
    assert await stage_of(client_for, expert, case) == keys[1]

    page = seed.page(case, seed.document(case), 1)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (case, page, expert),
    )
    decide_any_facts(admin, combo, reading, case, page)
    # every page read (and, where the same step decides facts, each one decided): the next step
    assert await stage_of(client_for, expert, case) == keys[keys.index(reading) + 1]

    admin.execute(
        "insert into app.report_versions (case_id, version_no, type, display_name) values (%s, 1, 'initial', 'r')",
        (case,),
    )
    assert await stage_of(client_for, expert, case) == step_with(combo, "report_stages")


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
async def test_a_stranger_gets_404(client_for: ClientFor, seed: Seed, combo: Combo) -> None:
    _, case = case_for(seed, combo)
    resp = await (await client_for(seed.person())).get(f"/v1/cases/{case}/steps/progress")
    assert resp.status_code == 404
