"""The "What I reviewed" appendix never states a year for an entry whose date is still to check (a served report is
locked). Made-up entries."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.features.report.scope_facts import scope_facts
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed
from tests.support.transcript_world import Spec, add_document, add_page

pytestmark = pytest.mark.anyio


@pytest.fixture
async def aconn(admin_dsn: str) -> Any:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


async def test_an_entry_whose_date_is_to_check_counts_under_no_year(
    api_db: Database, aconn: psycopg.AsyncConnection, seed: Seed
) -> None:
    crypto = CaseCrypto(LocalKeyProvider.generate())
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    doc = await add_document(aconn, case)
    specs = [
        Spec("zz_session", ("first",), day=date(1945, 6, 3)),
        Spec("zz_session", ("second",), day=date(2019, 3, 1)),
    ]
    built = await add_page(aconn, crypto, case, doc, 1, specs)
    await aconn.execute(
        "update app.record_entries set date_basis = 'please_check' where id = %s", (built.entry_ids[0],)
    )
    fact = insert_fact(seed.admin, case, built.page_id, "zz", value="x", word_ids=["p1w1"], status="suggested",
                       event_date=date(1945, 6, 3))  # fmt: skip

    async def years() -> list[tuple[int | None, bool]]:
        async with api_db.request(scope_for(expert)) as conn:
            got = await scope_facts(
                conn, case, SimpleNamespace(version=1),  # type: ignore[arg-type]
                read=[], opened=[], pages=[built.page_id],
            )  # fmt: skip
        return sorted(((e.year, e.to_check) for e in got.entries), key=str)

    assert await years() == [(1945, True), (2019, False)]
    seed.admin.execute("update app.facts set status = 'verified' where id = %s", (fact,))
    assert await years() == [(1945, False), (2019, False)]
