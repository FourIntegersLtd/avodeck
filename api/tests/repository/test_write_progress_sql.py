"""N-037: a question's points are not "done" until a kept point sits on one of the two sides."""

from __future__ import annotations

import uuid

import psycopg

from app.features.write.common import ANSWERABLE
from app.features.write.routes_progress import _SQL
from tests.support.contracts import add_fact, add_question
from tests.support.seed import Seed


def test_a_neutral_point_alone_is_not_done_and_a_point_on_a_side_is(seed: Seed, admin: psycopg.Connection) -> None:
    expert: uuid.UUID = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active")
    page = seed.page(case, seed.document(case), 1)
    question = add_question(admin, case, status="confirmed")

    def keep(side: str) -> None:
        admin.execute(
            "insert into app.points (case_id, question_id, fact_id, side, status, origin, fact_version)"
            " values (%s, %s, %s, %s, 'accepted', 'expert', 2)",
            (case, question, add_fact(admin, case, page, status="verified"), side),
        )

    def done() -> bool:
        row = admin.execute(_SQL, (case, list(ANSWERABLE))).fetchone()
        assert row is not None
        return bool(row[3])

    keep("neutral")
    assert done() is False
    keep("supports_claim")
    assert done() is True
