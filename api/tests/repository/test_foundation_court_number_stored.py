"""The court or claim number of a case (N-039): stored on the case, read through the core contract, named by
the jurisdiction pack, and cleared when the case is purged."""

from __future__ import annotations

import psycopg
import pytest

from app.core import packs
from app.core.contracts.case_identity import court_number
from app.core.routes.cases import CaseUpdate
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH_ROOT
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def test_the_number_is_trimmed_and_a_blank_one_is_none() -> None:
    assert CaseUpdate(court_number="  ZZ-12 ").court_number == "ZZ-12"
    assert CaseUpdate(court_number="   ").court_number is None
    assert "court_number" not in CaseUpdate().model_dump(exclude_unset=True)


def test_each_jurisdiction_names_the_number_in_its_own_words() -> None:
    library = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)
    words = [library.combine(*combo.codes).term("court_number") for combo in BOTH]
    assert all(words) and len(set(words)) == len(words)


async def test_it_is_read_from_the_case_and_cleared_by_a_purge(
    admin: psycopg.Connection, admin_dsn: str, worker_dsn: str, seed: Seed
) -> None:
    org, expert = seed.org(), seed.person()
    seed.membership(org, expert, "owner")
    case = seed.case(org, expert)
    admin.execute("update app.cases set court_number = 'ZZ-12' where id = %s", (case,))
    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await court_number(conn, case) == "ZZ-12"

    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        conn.execute("select app.purge_case(%s)", (case,))

    async with await psycopg.AsyncConnection.connect(admin_dsn) as conn:
        assert await court_number(conn, case) is None
