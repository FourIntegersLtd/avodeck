"""R2-07 (migration 1024): the support console's question state leaves out questions the expert removed.

`app.support_case_diagnostics` runs with its owner's rights, so the row-level policy that hides a removed
question (migration 0382) does not apply inside it.
"""

from __future__ import annotations

import uuid
from typing import cast

import psycopg
import pytest

from tests.support.seed import Seed


def state_seen_by_support(api_dsn: str, staff: uuid.UUID, case: uuid.UUID) -> str:
    with psycopg.connect(api_dsn, autocommit=True) as conn:
        conn.execute("select set_config('app.person_id', %s, false)", (str(staff),))
        row = conn.execute("select app.support_case_diagnostics(%s) -> 'questions' ->> 'state'", (case,)).fetchone()
    assert row is not None
    return cast(str, row[0])


@pytest.mark.parametrize(
    ("kept", "expected"),
    [((), "none"), (("confirmed",), "confirmed")],
    ids=["only a removed question", "a confirmed question and a removed one"],
)
def test_a_removed_question_is_not_counted(
    admin: psycopg.Connection, api_dsn: str, seed: Seed, kept: tuple[str, ...], expected: str
) -> None:
    expert, staff = seed.person(), seed.person()
    admin.execute("insert into app.support_staff (person_id) values (%s)", (staff,))
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    insert = (
        "insert into app.questions (case_id, number, text_verbatim, kind, source)"
        " values (%s, %s, 'x', 'x', 'expert') returning id"
    )
    for number, status in enumerate(kept, start=1):
        row = admin.execute(insert, (case, number)).fetchone()
        assert row is not None
        admin.execute("update app.questions set status = %s where id = %s", (status, row[0]))
    removed = admin.execute(insert, (case, len(kept) + 1)).fetchone()
    assert removed is not None
    admin.execute("update app.questions set removed_at = now() where id = %s", (removed[0],))

    assert state_seen_by_support(api_dsn, staff, case) == expected
