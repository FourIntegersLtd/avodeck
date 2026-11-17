"""Slice F, `app.case_expert_flag` (migrations 0612, 0613): the flag for a case's named expert.

`app.job_case_id` is a plain session setting, so the API role could set it itself and read another case's flag
through the job branch. Only the worker role may act as a case's job (as foundation migration 0027); the API role
gets the answer only for a case it can see.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from tests.support.seed import Seed

ASK = "select app.case_expert_flag(%s, 'focus_filter')"


@pytest.fixture
def case(seed: Seed, admin: psycopg.Connection) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    expert = seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert)
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values ('focus_filter', 'person', %s, true)",
        (expert,),
    )
    yield case, expert
    admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope_id = %s", (expert,))


def asked(dsn: str, case: uuid.UUID, *, job: uuid.UUID | None = None, person: uuid.UUID | None = None) -> bool:
    with psycopg.connect(dsn) as conn:
        if job:
            conn.execute("select set_config('app.job_case_id', %s, true)", (str(job),))
        if person:
            conn.execute("select set_config('app.person_id', %s, true)", (str(person),))
        row = conn.execute(ASK, (case,)).fetchone()
        return bool(row and row[0])


def test_the_api_role_cannot_read_another_cases_flag_by_setting_the_job_case(
    api_dsn: str, case: tuple[uuid.UUID, uuid.UUID]
) -> None:
    assert asked(api_dsn, case[0], job=case[0]) is False


def test_the_api_role_gets_the_flag_of_a_case_it_can_see(api_dsn: str, case: tuple[uuid.UUID, uuid.UUID]) -> None:
    assert asked(api_dsn, case[0], person=case[1]) is True


def test_the_api_role_gets_false_for_a_case_it_cannot_see(
    api_dsn: str, seed: Seed, case: tuple[uuid.UUID, uuid.UUID]
) -> None:
    assert asked(api_dsn, case[0], person=seed.person()) is False


def test_the_worker_role_still_gets_its_jobs_flag_and_nothing_for_another_case(
    worker_dsn: str, seed: Seed, case: tuple[uuid.UUID, uuid.UUID]
) -> None:
    assert asked(worker_dsn, case[0], job=case[0]) is True
    assert asked(worker_dsn, case[0], job=uuid.uuid4()) is False
