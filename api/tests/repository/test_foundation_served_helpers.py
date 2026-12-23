"""`core/contracts/served.py`: the two things slices F, G and I each wrote for themselves, the "nothing has been
served" refusal and the case's report build turn."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.served import require_served, take_report_turn
from app.core.errors import ApiError
from tests.support.contracts import add_report_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _case(seed: Seed) -> uuid.UUID:
    org = seed.org()
    expert = seed.person()
    seed.membership(org, expert, "owner")
    return seed.case(org, expert)


async def test_require_served_refuses_until_a_report_is_served_then_names_it(
    admin: psycopg.Connection, admin_dsn: str, seed: Seed
) -> None:
    case = _case(seed)
    add_report_version(admin, case)
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        with pytest.raises(ApiError) as refused:
            await require_served(conn, case)
    assert (refused.value.status, refused.value.code) == (409, "not_served")
    assert refused.value.message == "The report has not been served yet."

    served = add_report_version(admin, case, version_no=2, status="served")
    later = uuid.uuid4()
    admin.execute(
        "insert into app.report_versions (id, case_id, version_no, type, display_name)"
        " values (%s, %s, 3, 'supplementary', 'Zz')",
        (later, case),
    )
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("a" * 64, later))
    admin.execute("update app.report_versions set status = 'served' where id = %s", (later,))
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await require_served(conn, case) == served  # not the supplementary one


async def test_take_report_turn_holds_the_case_until_the_transaction_ends(
    admin: psycopg.Connection, admin_dsn: str, seed: Seed
) -> None:
    case = _case(seed)
    held = "select pg_try_advisory_xact_lock(hashtextextended(%s, 0))"
    key = (f"report_build:{case}",)
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        await take_report_turn(conn, case)
        assert admin.execute(held, key).fetchone() == (False,)
    assert admin.execute(held, key).fetchone() == (True,)


async def test_require_served_can_take_any_served_version_with_the_callers_words(
    admin: psycopg.Connection, admin_dsn: str, seed: Seed
) -> None:
    """R5-06: the trial screens open on any served version, and say their own refusal."""
    case = _case(seed)
    words = "Zz serve it first."
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        with pytest.raises(ApiError) as refused:
            await require_served(conn, case, any_type=True, message=words)
    assert (refused.value.status, refused.value.code, refused.value.message) == (409, "not_served", words)

    only = uuid.uuid4()
    admin.execute(
        "insert into app.report_versions (id, case_id, version_no, type, display_name)"
        " values (%s, %s, 1, 'supplementary', 'Zz')",
        (only, case),
    )
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("a" * 64, only))
    admin.execute("update app.report_versions set status = 'served' where id = %s", (only,))
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await require_served(conn, case, any_type=True) == only
        with pytest.raises(ApiError):
            await require_served(conn, case)
