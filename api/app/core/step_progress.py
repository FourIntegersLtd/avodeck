"""How far each step of a case's workflow is (architecture 5.2 `GET /cases/{case_id}/steps/progress`).

A pack step names the things to count in its `meters` (workflow.yaml); this file knows how to count
each one, read-only, from the shared tables. A step with no meters, or a meter nobody knows, has no
countable unit and answers null. So does every step while the case is still being set up: no total is known
until the bundle is prepared (N-010). Counts only: never page text, names or other patient data.

Two meters are special, so that there is one source for each count:

- `questions_with_opinion` is the writing slice's own "answered" count (`contracts/step_meters.py`);
- `report_stages` decides whether its step is finished and never changes the numbers shown.

Every meter the steps name is counted in one statement, so the whole answer is one round trip to the
database however many steps and meters the pack has.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import tuple_row

from app.core.contracts.set_aside import not_set_aside_sql

Count = tuple[int, int]  # (done, total)

ANSWERED_METER = "questions_with_opinion"
_TICK_ONLY = frozenset({"report_stages"})
# Case statuses in which pages, facts and questions are still arriving (state-machines.md).
NOT_YET_PREPARED = frozenset({"draft", "processing"})

_ANSWERED = "('confirmed', 'edited')"

# The facts there are to decide: on a page that is there to read, and not taken back by the system. A suggestion the
# system withdrew (a duplicate, a page read again) is stored as rejected, but nobody decided it.
_FACTS_TO_DECIDE = f"""from app.facts f join app.pages p on p.id = f.page_id
            where f.case_id = %(case)s and f.withdrawn_reason is null and {not_set_aside_sql("p")}"""

# Each meter as two scalar SQL expressions over the case (`%(case)s`): (done, total).
# Pages set aside are not there to read, as in the reader's own progress; a copy only suggested still is.
METERS: dict[str, tuple[str, str]] = {
    "pages_read": (
        f"""(select count(distinct r.page_id) from app.page_reads r join app.pages p on p.id = r.page_id
            where r.case_id = %(case)s and {not_set_aside_sql("p")})""",
        f"""(select count(*) from app.pages p
            where p.bundle_id = (select bundle_id from app.cases where id = %(case)s) and {not_set_aside_sql("p")})""",
    ),
    "questions_confirmed": (
        f"(select count(*) from app.questions where case_id = %(case)s and status in {_ANSWERED})",
        "(select count(*) from app.questions where case_id = %(case)s)",
    ),
    "facts_decided": (
        f"(select count(*) {_FACTS_TO_DECIDE} and f.status <> 'suggested')",
        f"(select count(*) {_FACTS_TO_DECIDE})",
    ),
    "questions_with_opinion": (
        f"""(select count(*) from app.questions q where q.case_id = %(case)s and q.status in {_ANSWERED}
             and exists (select 1 from app.opinions o where o.question_id = q.id))""",
        f"(select count(*) from app.questions where case_id = %(case)s and status in {_ANSWERED})",
    ),
    # Of four stages, how many are reached: a report built, its final check passed, locked, served.
    "report_stages": (
        """((exists (select 1 from app.report_versions where case_id = %(case)s and status <> 'withdrawn'))::int
            + (exists (select 1 from app.final_check_runs where case_id = %(case)s and passed))::int
            + (exists (select 1 from app.report_versions
                       where case_id = %(case)s and status in ('locked', 'served')))::int
            + (exists (select 1 from app.report_versions where case_id = %(case)s and status = 'served'))::int)""",
        "4",
    ),
}


def _columns(meters: list[str], case: str = "%(case)s") -> str:
    """Each meter's (done, total) as columns, about the case `case` names."""
    return ", ".join(sql.replace("%(case)s", case) for m in meters for sql in METERS[m])


def _pairs(meters: list[str], values: Sequence[Any]) -> dict[str, Count]:
    return {m: (int(values[2 * i]), int(values[2 * i + 1])) for i, m in enumerate(meters)}


def finished(counts: Mapping[str, Count], meters: list[str]) -> bool:
    """Whether every meter has something to count and all of it is done."""
    return all(0 < counts[m][1] <= counts[m][0] for m in meters)


async def meter_counts(conn: AsyncConnection, case_id: uuid.UUID, meters: list[str]) -> dict[str, Count]:
    """(done, total) for each known meter named, all counted in one statement."""
    known = sorted({m for m in meters if m in METERS})
    if not known:
        return {}
    columns = _columns(known)
    cur = conn.cursor(row_factory=tuple_row)
    await cur.execute(f"select {columns}", {"case": case_id})  # noqa: S608 (fixed SQL above)
    row = await cur.fetchone()
    assert row is not None
    return _pairs(known, row)


async def step_counts(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    steps: list[dict[str, Any]],
    *,
    prepared: bool,
    answered: Count | None,
) -> list[dict[str, Any]]:
    """One entry per pack step: `done`, `total`, `percent` (null when there is no count to show) and `finished`.

    `answered` is the writing slice's count, or None when this person may not see it.
    """
    counts = await meter_counts(conn, case_id, [m for step in steps for m in step.get("meters", [])])
    if answered is None:
        counts.pop(ANSWERED_METER, None)
    elif ANSWERED_METER in counts:
        counts[ANSWERED_METER] = answered
    return [_step(step, counts if prepared else {}) for step in steps]


def _step(step: dict[str, Any], counts: dict[str, Count]) -> dict[str, Any]:
    meters = [m for m in step.get("meters", []) if m in METERS]
    empty = {"key": step["key"], "done": None, "total": None, "percent": None, "finished": False}
    if not meters or any(m not in counts for m in meters):
        return empty
    done_all = finished(counts, meters)
    shown = [counts[m] for m in meters if m not in _TICK_ONLY]
    if not shown:
        return {**empty, "finished": done_all}
    done, total = sum(d for d, _ in shown), sum(t for _, t in shown)
    if total == 0:
        return {**empty, "done": 0, "total": 0}
    return {**empty, "done": done, "total": total, "percent": round(100 * done / total), "finished": done_all}


async def reached_steps(conn: AsyncConnection, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Count]]:
    """Every meter for each of the cases, in one statement: where each case's work has got to (`core/stage.py`)."""
    if not case_ids:
        return {}
    names = sorted(METERS)
    columns = _columns(names, "c.id")
    cur = conn.cursor(row_factory=tuple_row)
    await cur.execute(f"select c.id, {columns} from app.cases c where c.id = any(%s)", (case_ids,))  # noqa: S608
    return {row[0]: _pairs(names, row[1:]) for row in await cur.fetchall()}
