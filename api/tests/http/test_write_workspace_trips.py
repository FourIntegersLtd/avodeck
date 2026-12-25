"""Opening a question asks the database for each thing once (the expert waits for every trip).

`GET .../workspace` reads the question's row once, does not read or open the saved opinion's words a second time
to place its warnings, and counts the accounts that differ in the database instead of opening every witness
claim. Saving an opinion places its warnings on the words it has just saved. What the screen gets is unchanged.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto
from app.core.db import Database
from app.features.write.lint_store import BODY
from app.features.write.routes_witness import claim_purpose
from tests.fixtures.write.world import Reads, World, app_for, build, of_the_packs_kind
from tests.support.contracts import add_question
from tests.support.db import ClientFor
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

# Two of these find the dates the guidance is for: whether focused review is on, and the case's period of care.
EMPTY_TRIPS = 21  # statements to open a question with no saved opinion
SAVED_TRIPS = 24  # ... and with one
POINTS_TRIPS = 24  # ... to open its points


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    return of_the_packs_kind(admin, build(seed, admin, combo, reads), combo)


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The purpose of every sealed value the request opens."""
    seen: list[str] = []
    real = CaseCrypto.decrypt

    async def decrypt(self: CaseCrypto, conn: Any, case_id: uuid.UUID, blob: bytes, *, purpose: str) -> bytes:
        seen.append(purpose)
        return await real(self, conn, case_id, blob, purpose=purpose)

    monkeypatch.setattr(CaseCrypto, "decrypt", decrypt)
    return seen


async def look(client: Any, w: World) -> tuple[dict[str, Any], int]:
    got = await client.get(w.url(f"questions/{w.question}/workspace"))
    assert got.status_code == 200, got.text
    match = re.search(r"queries=(\d+)", got.headers["server-timing"])
    assert match
    return got.json(), int(match.group(1))


async def save(client: Any, w: World, version: int = 0) -> tuple[dict[str, Any], int]:
    got = await client.put(
        w.url(f"questions/{w.question}/opinion"),
        json={"body": "First. Review was in 3 weeks.", "citation_refs": [], "view": None, "provisional": True},
        headers={"If-Match": f'"{version}"'},
    )
    assert got.status_code == 200, got.text
    match = re.search(r"queries=(\d+)", got.headers["server-timing"])
    assert match
    return got.json(), int(match.group(1))


async def add_claim(app: FastAPI, admin_dsn: str, w: World, index: int, verdict: str, sealed: bytes | None) -> None:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        words = sealed or await app.state.crypto.encrypt(
            conn, w.case, b"Made-up words.", purpose=claim_purpose(w.document, index)
        )
        await conn.execute(
            "insert into app.witness_claims (case_id, document_id, claim_index, text_verbatim, word_ids, verdict)"
            " values (%s, %s, %s, %s, %s, %s)",
            (w.case, w.document, index, words, [f"{w.read_page}/w1"], verdict),
        )


async def test_opening_a_question_reads_each_thing_once(client_for: ClientFor, world: World, opened: list[str]) -> None:
    client = await client_for(world.expert)
    await look(client, world)  # the first look also fetches the case's key
    before, trips = await look(client, world)
    assert (before["opinion"], trips) == (None, EMPTY_TRIPS)

    saved, _ = await save(client, world)
    await look(client, world)
    opened.clear()
    after, trips = await look(client, world)
    assert after["opinion"] == saved
    [issue] = after["opinion"]["lint"]
    assert (issue["sentence_index"], issue["sentence_start"], issue["sentence_end"]) == (1, 7, 29)
    assert trips == SAVED_TRIPS
    assert opened.count(BODY) == 1


async def test_the_points_screen_reads_the_question_once(client_for: ClientFor, world: World) -> None:
    client = await client_for(world.expert)
    path = world.url(f"questions/{world.question}/points")
    await client.get(path)  # the first look also fetches the case's key
    got = await client.get(path)
    match = re.search(r"queries=(\d+)", got.headers["server-timing"])
    assert match
    assert (got.json()["question"]["number"], int(match.group(1))) == (1, POINTS_TRIPS)


async def test_saving_places_the_warnings_without_reading_the_words_back(
    client_for: ClientFor, world: World, opened: list[str]
) -> None:
    client = await client_for(world.expert)
    first, _ = await save(client, world)
    opened.clear()
    again, _ = await save(client, world, version=first["version"])
    [issue] = again["lint"]
    assert (issue["sentence_index"], issue["sentence_start"], issue["sentence_end"]) == (1, 7, 29)
    assert opened.count(BODY) == 1  # the answer's own copy of the saved words


async def test_accounts_that_differ_are_counted_without_opening_a_claim(
    client_for: ClientFor, world: World, app: FastAPI, admin_dsn: str, opened: list[str]
) -> None:
    """The model's verdict counts until the expert gives their own; a dismissed claim never counts. The question
    has no points, and the count is the case's."""
    client = await client_for(world.expert)
    _, without = await look(client, world)
    for index, verdict in enumerate(["contradicts", "contradicts", "contradicts", "supports", "not_addressed"]):
        await add_claim(app, admin_dsn, world, index, verdict, None)
    got, _ = await look(client, world)
    assert got["points"]["differ"] == 3
    claims = (await client.get(world.url(f"questions/{world.question}/points"))).json()["claims"]
    decide = {
        0: {"status": "edited", "expert_verdict": "supports"},
        1: {"status": "dismissed"},
        3: {"status": "edited", "expert_verdict": "contradicts"},
    }
    for claim in claims:
        if (change := decide.get(claim["claim_index"])) is not None:
            done = await client.patch(
                world.url(f"witness-claims/{claim['id']}"),
                json=change,
                headers={"If-Match": f'"{claim["version"]}"'},
            )
            assert done.status_code == 200, done.text
    opened.clear()
    got, trips = await look(client, world)
    assert got["points"]["differ"] == 2  # 2 as the model said, 3 as the expert said
    assert {s["count"] for s in got["points"]["sides"]} == {0}
    assert trips <= without
    assert not [p for p in opened if p.startswith("witness_claim/")]


async def test_a_question_that_is_not_the_cases_or_not_confirmed_is_not_found(
    client_for: ClientFor, world: World, seed: Seed, admin: psycopg.Connection
) -> None:
    """The other case is the same expert's own, so only the case in the path keeps its question out."""
    org = seed.org(kind="personal", members={world.expert: "owner"})
    elsewhere = add_question(admin, seed.case(org, world.expert), status="confirmed")
    unconfirmed = add_question(admin, world.case, number=2)
    client = await client_for(world.expert)
    for question in (elsewhere, unconfirmed, uuid.uuid4()):
        for screen in ("workspace", "points"):
            assert (await client.get(world.url(f"questions/{question}/{screen}"))).status_code == 404
