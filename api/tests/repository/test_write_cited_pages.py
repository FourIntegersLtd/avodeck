"""N-015: the screen is told the page of every cited fact, so it never has to say "(cited fact 1)"."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.features.write.routes_opinion import OpinionIn, _write, opinion_out
from tests.support.contracts import add_question
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_a_saved_opinion_names_the_page_of_each_citation(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert: uuid.UUID = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active")
    page = seed.page(case, seed.document(case), 77)
    question = add_question(admin, case, status="confirmed")
    ref = {"fact_id": str(uuid.uuid4()), "page_id": str(page), "quote_verbatim": "made-up words", "fact_version": 1}
    crypto = CaseCrypto(LocalKeyProvider.generate())

    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        saving = OpinionIn(body="View [[cite:1]].", citation_refs=[ref])  # type: ignore[list-item]
        row = await _write(conn, crypto, case, question, None, saving)
        out = await opinion_out(conn, crypto, row)

    assert out.model_dump(mode="json")["cited_pages"] == {str(page): 77}
