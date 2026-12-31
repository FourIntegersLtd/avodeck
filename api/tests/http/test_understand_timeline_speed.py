"""The timeline on a long case (QA of 25 December 2026, ROUGH-019).

On a 900-page case the counts read every open thing to look at again for every entry, and the gaps asked the
database once for each thing to look at, so one statement came close to the API's limit (a 503 `busy`) and the reply
took seconds. The work must not multiply: a fixed number of statements whatever the case holds, and each list read
once in a statement. Both are counted, never timed, so a slow machine cannot fail them.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core import db
from app.core.contracts import record_gaps
from tests.http.test_understand_routes_timeline import Case
from tests.support.db import ClientFor
from tests.support.seed import Seed
from tests.support.timeline_big_case import Size, fill

pytestmark = pytest.mark.anyio

MOST_STATEMENTS = 35
"""For a whole request: sign-in, access, the case's packs and the timeline itself."""
READ_ONCE = ("findings", "fact_question_links")
VIEWS: dict[str, dict[str, Any]] = {
    "whole": {},
    "page": {"limit": 50},
    "not_linked": {"only": "not_linked"},
    "things_to_look": {"only": "things_to_look"},
}


def _long_case(seed: Seed, size: Size, questions: int) -> Case:
    case = Case(seed)
    first = [case.question(n, f"zz {n}?") for n in range(1, questions + 1)][0]
    kinds = list(dict.fromkeys(str(k) for lane in case.pack.lanes() for k in lane.get("kinds") or []))
    fill(seed.admin, case.id, case.doc, case.expert, kinds, size, first)
    return case


async def _statements(client: Any, case: Case, params: dict[str, Any]) -> int:
    resp = await client.get(f"/v1/cases/{case.id}/timeline", params=params)
    assert resp.status_code == 200, resp.text
    match = re.search(r"queries=(\d+)", resp.headers["server-timing"])
    assert match is not None
    return int(match.group(1))


async def test_the_number_of_statements_does_not_grow_with_the_case(client_for: ClientFor, seed: Seed) -> None:
    small = _long_case(seed, Size(pages=4, links=2, findings=2, overrides=1), questions=1)
    large = _long_case(seed, Size(pages=60, links=100, findings=60, overrides=20), questions=8)
    few, many = await client_for(small.expert), await client_for(large.expert)
    await _statements(few, small, {})  # the first request of a process also reads what is then kept
    for name, params in VIEWS.items():
        counts = await _statements(few, small, params), await _statements(many, large, params)
        assert counts[1] <= counts[0], (name, counts)
        assert counts[1] <= MOST_STATEMENTS, (name, counts)


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[Any, Any]]]:
    """Every statement with parameters the app runs, in order."""
    seen: list[tuple[Any, Any]] = []
    execute = db._CountingCursor.execute

    async def note(self: Any, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if params is not None:
            seen.append((query, params))
        return await execute(self, query, params, **kwargs)

    monkeypatch.setattr(db._CountingCursor, "execute", note)
    yield seen


def _scans(plan: dict[str, Any]) -> Iterator[tuple[str, int]]:
    if "Relation Name" in plan:
        yield str(plan["Relation Name"]), int(plan["Actual Loops"])
    for below in plan.get("Plans", []):
        yield from _scans(below)


def _repeats(api_dsn: str, person: uuid.UUID, statements: list[tuple[Any, Any]]) -> dict[str, int]:
    """The most often one statement went through each table of READ_ONCE, as the person, by EXPLAIN ANALYZE."""
    most: dict[str, int] = {}
    with psycopg.connect(api_dsn) as conn:
        conn.execute("select set_config('app.person_id', %s, true)", (str(person),))
        for query, params in statements:
            if not any(f"app.{table} " in query for table in READ_ONCE):
                continue
            row = conn.execute("explain (analyze, format json) " + query, params).fetchone()
            assert row is not None
            for table, loops in _scans(row[0][0]["Plan"]):
                if table in READ_ONCE:
                    most[table] = max(most.get(table, 0), loops)
    return most


async def test_no_statement_goes_through_a_list_again_for_every_entry(
    client_for: ClientFor, seed: Seed, api_dsn: str, ran: list[tuple[Any, Any]]
) -> None:
    case = _long_case(seed, Size(pages=60, links=100, findings=60, overrides=20), questions=2)
    client = await client_for(case.expert)
    question = seed.admin.execute(
        "select id from app.questions where case_id = %s and number = 1", (case.id,)
    ).fetchone()
    assert question is not None
    for name, params in {**VIEWS, "question": {"question_id": str(question[0])}}.items():
        ran.clear()
        await _statements(client, case, params)
        assert _repeats(api_dsn, case.expert, list(ran)) == {"findings": 1, "fact_question_links": 1}, name


async def test_the_quiet_spells_are_read_once_for_all_the_things_to_look_at(client_for: ClientFor, seed: Seed) -> None:
    case = _long_case(seed, Size(pages=30, links=5, findings=30, overrides=2), questions=1)
    reads = 0
    slice_a = record_gaps.reader.get()
    assert slice_a is not None

    async def read(*args: Any) -> list[record_gaps.RecordGap]:
        nonlocal reads
        reads += 1
        return await slice_a(*args)

    with record_gaps.reader.override(read):
        resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    assert len(resp.json()["gaps"]) == 30
    assert reads == 1
