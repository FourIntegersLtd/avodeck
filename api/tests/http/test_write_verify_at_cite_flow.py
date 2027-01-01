"""Flag `verify_at_cite`: the whole path through the reader's own route, on a real page with words.

A finding is offered, citing it unchecked is refused `not_citable`, checking it through
`POST .../facts/{id}/verify` (the reader's route, unchanged) makes it citable, and a role without the
verification duty cannot check it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.write.services import configure
from tests.fixtures.stub_facts import load_stub_facts
from tests.support.contracts import add_question
from tests.support.db import ClientFor
from tests.support.packs import LAUNCH
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    from tests.support.files import build_app

    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


async def test_verify_then_cite_succeeds_and_a_role_without_the_duty_cannot_verify(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: ClientFor,
    app: FastAPI,
) -> None:
    configure(None)
    expert, helper = seed.person(), seed.person()
    org = seed.org(kind="team", members={expert: "expert", helper: "assistant"})
    case = seed.case(org, expert, status="active", members={helper: "assistant"}, packs=LAUNCH.case_row())
    seed.flag("verify_at_cite", "person", expert)
    page = (await load_stub_facts(aconn, case, pages=[118], crypto=CRYPTO))[118].page_id
    question = add_question(admin, case, status="confirmed")
    client = await client_for(expert)
    base = f"/v1/cases/{case}"
    assert (await client.post(f"{base}/pages/118/read", json=read_body(case, 118, 20))).status_code == 200
    facts = (await client.get(f"{base}/pages/118/facts")).json()["facts"]
    fact = next(f for f in facts if f["value"] and f["word_ids"])

    got = (await client.get(f"{base}/questions/{question}/workspace")).json()
    assert fact["id"] in {s["fact_id"] for s in got["suggested"]}

    def opinion() -> dict[str, Any]:
        ref = {"fact_id": fact["id"], "page_id": str(page), "quote_verbatim": fact["value"]}
        return {"body": "As recorded [[cite:1]].", "citation_refs": [ref], "view": None, "provisional": False}

    put = f"{base}/questions/{question}/opinion"
    refused = await client.put(put, json=opinion(), headers={"If-Match": '"0"'})
    assert (refused.status_code, refused.json()["error"]["reason"]) == (422, "not_citable")

    other = await client_for(helper)
    no = await other.post(
        f"{base}/facts/{fact['id']}/verify", json={"action": "correct"}, headers={"if-match": etag(fact["version"])}
    )
    assert no.status_code in (403, 404)

    done = await client.post(
        f"{base}/facts/{fact['id']}/verify", json={"action": "correct"}, headers={"if-match": etag(fact["version"])}
    )
    assert done.status_code == 200, done.text
    after = (await client.get(f"{base}/questions/{question}/workspace")).json()
    assert fact["id"] not in {s["fact_id"] for s in after["suggested"]}
    saved = await client.put(put, json=opinion(), headers={"If-Match": '"0"'})
    assert saved.status_code == 200, saved.text
