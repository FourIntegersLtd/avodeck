"""Checking a fact never dates it with a birth date (F12): neither a recorded one nor one printed after a birth label.
Made-up pages."""

from __future__ import annotations

from datetime import date

import psycopg
import pytest

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.packs import default_library
from app.features.reader import timeline_date
from app.features.setup.identity import save_identity
from tests.support.db import scope_for
from tests.support.packs import LAUNCH
from tests.support.seed import Seed
from tests.support.transcript_world import Spec, add_document, add_page

pytestmark = pytest.mark.anyio


@pytest.fixture
async def aconn(admin_dsn: str):  # type: ignore[no-untyped-def]
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.mark.parametrize(
    ("line", "recorded"),
    [("born 14/03/1969 TSH 4", True), ("DOB 14/03/1969 TSH 4", False)],
    ids=["recorded", "labelled"],
)
async def test_a_checked_fact_is_not_dated_with_a_birth_date(
    line: str, recorded: bool, api_db: Database, aconn: psycopg.AsyncConnection, seed: Seed
) -> None:
    crypto = CaseCrypto(LocalKeyProvider.generate())
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row())
    doc = await add_document(aconn, case)
    built = await add_page(aconn, crypto, case, doc, 1, [Spec("zz_session", (line,))])
    async with api_db.request(scope_for(expert)) as conn:
        if recorded:
            born = date(1969, 3, 14)
            await save_identity(conn, crypto, case, name="Zz Person", other_names=[], date_of_birth=born)
        got = await timeline_date.resolve_for_verify(
            conn, crypto, default_library(), case, built.page_id, "consultation", {}, built.word_ids
        )
    assert got == (None, None)


@pytest.mark.parametrize("line", ["12/05/60 TSH 4", "12/05/1960 TSH 4"], ids=["two-digit year", "printed in full"])
async def test_checking_a_fact_dated_before_the_birth_gives_no_date_and_says_to_check(
    line: str, api_db: Database, aconn: psycopg.AsyncConnection, seed: Seed
) -> None:
    """The same answer as at ingest: the resolver had the date of birth and no guard."""
    crypto = CaseCrypto(LocalKeyProvider.generate())
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row())
    doc = await add_document(aconn, case)
    built = await add_page(aconn, crypto, case, doc, 1, [Spec("zz_session", (line,))])
    async with api_db.request(scope_for(expert)) as conn:
        await save_identity(conn, crypto, case, name="Zz Person", other_names=[], date_of_birth=date(1969, 3, 14))
        got = await timeline_date.resolve_for_verify(
            conn, crypto, default_library(), case, built.page_id, "consultation", {}, built.word_ids
        )
    assert got == (None, "please_check")
