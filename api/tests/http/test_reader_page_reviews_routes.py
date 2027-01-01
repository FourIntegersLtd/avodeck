"""Slice B, ADR 0050: what the expert records about a page's states, behind `PIPELINE_PROGRESSIVE_READY`.

- `GET /v1/cases/{id}/reading-state`: counts and each page's state; `enabled: false` with the flag off.
- `GET /v1/cases/{id}/pages/{n}/review`: what is open on a page (423 until read).
- `POST .../pages/{n}/late-facts/acknowledge`, `.../facts/{fact_id}/resolve`,
  `.../pages/{n}/regions/{region_id}/disposition`, `.../pages/{n}/own-eyes`.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts.facts import citable_facts
from app.core.contracts.reading import PageReads
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.pipeline.paths import word_purpose
from tests.support.contracts import add_fact, add_report_version
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())
PICTURE = b"a made-up page picture"
IMAGE_PATH = "cases/zz/pages/1/page.jpg"
WORDS = {"w1": "9", "w2": "ug/L", "w3": "7", "w4": "ug/L"}


class OnePicture:
    """The page picture as the store holds it: sealed, under its own path."""

    def __init__(self) -> None:
        self.stored: dict[str, bytes] = {}

    async def get(self, path: str) -> bytes:
        return self.stored[path]


@pytest.fixture
def storage() -> OnePicture:
    return OnePicture()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], storage: OnePicture) -> FastAPI:
    from tests.support.files import build_app

    return build_app(api_db, auth_env, storage=storage, crypto=CRYPTO)


@pytest.fixture(autouse=True)
def flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "true")


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def world(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: OnePicture,
    client_for: Any,
) -> dict[str, Any]:
    expert, assistant, outsider = seed.person(), seed.person(), seed.person()
    seed.org(kind="personal", members={outsider: "owner"})
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row()
    )
    seed.case_member(case, assistant, "assistant", added_by=expert)
    document = seed.document(case)
    pages = {n: seed.page(case, document, n) for n in (1, 2)}
    for page in pages.values():
        for n, (word, text) in enumerate(WORDS.items(), 1):
            sealed = await CRYPTO.encrypt(aconn, case, text.encode(), purpose=word_purpose(page, word))
            admin.execute(
                "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                " select id, bundle_id, %s, %s, %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
                " from app.pages where id = %s",
                (n, word, sealed, page),
            )
    admin.execute("update app.pages set image_path = %s where id = %s", (IMAGE_PATH, pages[1]))
    storage.stored[IMAGE_PATH] = await CRYPTO.encrypt(aconn, case, PICTURE, purpose=IMAGE_PATH)
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "pages": pages,
        "url": f"/v1/cases/{case}",
        "client": await client_for(expert),
        "helper": await client_for(assistant),
        "outsider": await client_for(outsider),
    }


def fact(admin: psycopg.Connection, w: dict[str, Any], needs: str | None = None, page: int = 1) -> uuid.UUID:
    fid = add_fact(admin, w["case"], w["pages"][page], word_ids=["w1", "w2"])
    if needs:
        admin.execute("update app.facts set needs_resolution = %s where id = %s", ([needs], fid))
    return fid


def region(admin: psycopg.Connection, w: dict[str, Any]) -> uuid.UUID:
    row = admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w3}', 'not_asked') returning id",
        (w["pages"][1],),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def read(w: dict[str, Any], page: int = 1, client: str = "client") -> None:
    response = await w[client].post(f"{w['url']}/pages/{page}/read", json={"dwell_seconds": 5})
    assert response.status_code == 200


async def review(w: dict[str, Any], page: int = 1) -> dict[str, Any]:
    response = await w["client"].get(f"{w['url']}/pages/{page}/review")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def verify(w: dict[str, Any], admin: psycopg.Connection, fid: uuid.UUID) -> Any:
    row = admin.execute("select version from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    return await w["client"].post(
        f"{w['url']}/facts/{fid}/verify", json={"action": "correct"}, headers={"if-match": etag(row[0])}
    )


async def acknowledge(w: dict[str, Any], digest: str | None = None) -> Any:
    digest = digest or (await review(w))["result_hash"]
    return await w["client"].post(f"{w['url']}/pages/1/late-facts/acknowledge", json={"result_hash": digest})


async def citable(w: dict[str, Any], aconn: psycopg.AsyncConnection) -> set[uuid.UUID]:
    return {f.id for f in await citable_facts(aconn, w["case"], PageReads(), CRYPTO)}


async def test_late_facts_cannot_be_verified_until_acknowledged(
    world: dict[str, Any], admin: psycopg.Connection, aconn: psycopg.AsyncConnection
) -> None:
    await read(world)
    fid = fact(admin, world, "late")
    assert (await review(world))["new_information"] is True
    assert (await verify(world, admin, fid)).status_code == 409
    assert (await acknowledge(world)).status_code == 200
    assert (await review(world))["new_information"] is False
    assert (await verify(world, admin, fid)).status_code == 200
    assert (await review(world))["new_information"] is False  # the expert's own check is not a change
    assert fid in await citable(world, aconn)


async def test_a_later_change_to_the_page_ends_the_acknowledgement(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    fid = fact(admin, world, "late")
    assert (await acknowledge(world)).status_code == 200
    fact(admin, world)  # the system adds another
    assert (await review(world))["new_information"] is True
    refused = await verify(world, admin, fid)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "new_information"
    assert (await acknowledge(world)).status_code == 200
    assert (await verify(world, admin, fid)).status_code == 200


async def test_acknowledging_an_old_result_set_is_409(world: dict[str, Any], admin: psycopg.Connection) -> None:
    await read(world)
    fact(admin, world, "late")
    seen = (await review(world))["result_hash"]
    fact(admin, world, "late")
    response = await acknowledge(world, seen)
    assert response.status_code == 409 and response.json()["error"]["code"] == "changed"
    assert admin.execute(
        "select count(*) from app.late_fact_acknowledgements where case_id = %s", (world["case"],)
    ).fetchone() == (0,)


def actions(w: dict[str, Any], fid: uuid.UUID, rid: uuid.UUID) -> list[tuple[str, dict[str, Any]]]:
    digest = {"result_hash": "0" * 64}
    return [
        ("pages/1/late-facts/acknowledge", digest),
        (f"facts/{fid}/resolve", {**digest, "item": "incomplete", "choice": "complete_as_is"}),
        (f"pages/1/regions/{rid}/disposition", {**digest, "disposition": "no_fact"}),
        ("pages/1/own-eyes", {**digest, "outcome": "legible"}),
    ]


async def test_every_action_is_locked_until_the_page_is_read(world: dict[str, Any], admin: psycopg.Connection) -> None:
    fid, rid = fact(admin, world, "incomplete"), region(admin, world)
    assert (await world["client"].get(f"{world['url']}/pages/1/review")).status_code == 423
    for path, body in actions(world, fid, rid):
        response = await world["client"].post(f"{world['url']}/{path}", json=body)
        assert response.status_code == 423, path
        assert response.json()["error"]["code"] == "blind_read"
    assert (
        await world["helper"].post(f"{world['url']}/pages/1/own-eyes", json=actions(world, fid, rid)[3][1])
    ).status_code == 423


async def test_someone_outside_the_case_gets_404_and_the_wrong_role_403(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    fid, rid = fact(admin, world, "incomplete"), region(admin, world)
    await read(world, client="helper")
    for path, body in actions(world, fid, rid):
        outside = await world["outsider"].post(f"{world['url']}/{path}", json=body)
        assert outside.status_code == 404, path
        if not path.endswith("own-eyes"):
            assert (await world["helper"].post(f"{world['url']}/{path}", json=body)).status_code == 403, path
    for path in ("reading-state", "pages/1/review"):
        assert (await world["outsider"].get(f"{world['url']}/{path}")).status_code == 404


async def test_a_conflict_shows_both_provenances_and_settling_makes_it_citable(
    world: dict[str, Any], admin: psycopg.Connection, aconn: psycopg.AsyncConnection
) -> None:
    await read(world)
    fid = fact(admin, world, "conflict")
    admin.execute(
        'update app.facts set field_word_ids = \'{"value": ["w1", "w2"]}\','
        ' conflict_word_ids = \'{"value": [["w3", "w4"]]}\' where id = %s',
        (fid,),
    )
    seen = await review(world)
    [item] = seen["items"]
    assert item["fact_id"] == str(fid) and item["needs"] == ["conflict"]
    assert item["conflicts"] == [{"field": "value", "first_word_ids": ["w1", "w2"], "other_word_ids": [["w3", "w4"]]}]
    assert (await verify(world, admin, fid)).status_code == 409
    response = await world["client"].post(
        f"{world['url']}/facts/{fid}/resolve",
        json={
            "result_hash": seen["result_hash"],
            "item": "conflict",
            "field": "value",
            "choice": "keep_other",
            "word_ids": ["w3", "w4"],
        },
    )
    assert response.status_code == 200, response.text
    assert (await review(world))["items"] == []
    checked = await verify(world, admin, fid)
    assert checked.status_code == 200, checked.text
    assert checked.json()["value"] == "7 ug/L" and set(checked.json()["word_ids"]) == {"w3", "w4"}
    assert fid in await citable(world, aconn)
    row = admin.execute("select choice, word_ids from app.fact_resolutions where fact_id = %s", (fid,)).fetchone()
    assert row == ("keep_other", ["w3", "w4"])


async def test_settling_a_duplicate_settles_both_facts(world: dict[str, Any], admin: psycopg.Connection) -> None:
    await read(world)
    first = fact(admin, world, "possible_duplicate")
    second = fact(admin, world, "possible_duplicate", page=2)
    admin.execute(
        "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
        (world["case"], first, second),
    )
    seen = await review(world)
    [pair] = seen["items"][0]["duplicates"]
    assert (pair["fact_id"], pair["page_no"]) == (None, None)  # its page is not read: nothing about it
    body = {
        "result_hash": seen["result_hash"],
        "item": "possible_duplicate",
        "choice": "same_record",
        "other_fact_id": str(second),
    }
    assert (await world["client"].post(f"{world['url']}/facts/{first}/resolve", json=body)).status_code == 423
    await read(world, page=2)
    [pair] = (await review(world))["items"][0]["duplicates"]
    assert (pair["fact_id"], pair["page_no"]) == (str(second), 2)
    response = await world["client"].post(f"{world['url']}/facts/{first}/resolve", json=body)
    assert response.status_code == 200, response.text
    rows = admin.execute("select needs_resolution from app.facts where id = any(%s)", ([first, second],)).fetchall()
    assert rows == [([],), ([],)]
    assert admin.execute(
        "select count(*) from app.fact_possible_duplicates where case_id = %s and resolved_at is null",
        (world["case"],),
    ).fetchone() == (0,)


async def test_each_region_disposition_is_recorded_once_and_a_change_is_a_new_event(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    rid = region(admin, world)
    seen = await review(world)
    [shown] = seen["regions"]
    assert (shown["id"], shown["word_ids"], shown["disposition"]) == (str(rid), ["w3"], None)
    url = f"{world['url']}/pages/1/regions/{rid}/disposition"
    for disposition in ("illegible", "illegible", "no_fact"):
        body = {"result_hash": seen["result_hash"], "disposition": disposition}
        assert (await world["client"].post(url, json=body)).status_code == 200
    rows = admin.execute(
        "select disposition from app.region_dispositions where region_id = %s order by at", (rid,)
    ).fetchall()
    assert rows == [("illegible",), ("no_fact",)]
    assert (await review(world))["regions"][0]["disposition"] == "no_fact"
    admin.execute("update app.page_regions set superseded_at = now() where id = %s", (rid,))
    body = {"result_hash": seen["result_hash"], "disposition": "no_fact"}
    assert (await world["client"].post(url, json=body)).status_code == 409


async def own_eyes(w: dict[str, Any], client: str = "client", **extra: Any) -> Any:
    digest = (await review(w))["result_hash"]
    body = {"result_hash": digest, "outcome": "partly_legible", **extra}
    return await w[client].post(f"{w['url']}/pages/1/own-eyes", json=body)


async def test_own_eyes_hash_is_the_servers(
    world: dict[str, Any], admin: psycopg.Connection, aconn: psycopg.AsyncConnection
) -> None:
    await read(world)
    response = await own_eyes(world, image_sha256="f" * 64, limitation="The foot of the page is cut off.")
    assert response.status_code == 200, response.text
    row = admin.execute(
        "select id, image_sha256, limitation_sealed from app.own_eyes_checks where case_id = %s", (world["case"],)
    ).fetchone()
    assert row is not None and row[1] == hashlib.sha256(PICTURE).hexdigest()
    assert b"cut off" not in bytes(row[2])
    opened = await CRYPTO.decrypt(aconn, world["case"], bytes(row[2]), purpose=f"own_eyes_checks/{row[0]}/limitation")
    assert opened == b"The foot of the page is cut off."
    assert response.json()["by_named_expert"] is True


async def test_own_eyes_makes_no_citable_fact(
    world: dict[str, Any], admin: psycopg.Connection, aconn: psycopg.AsyncConnection
) -> None:
    await read(world)
    assert (await own_eyes(world)).status_code == 200
    assert admin.execute("select count(*) from app.facts where case_id = %s", (world["case"],)).fetchone() == (0,)
    assert await citable(world, aconn) == set()
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert [p["checked_by_you"] for p in state["pages"]] == [True, False]


async def test_a_delegates_own_eyes_check_is_marked_as_not_the_named_experts(
    world: dict[str, Any],
) -> None:
    await read(world)
    await read(world, client="helper")
    response = await own_eyes(world, client="helper")
    assert response.status_code == 200, response.text
    assert response.json()["by_named_expert"] is False
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert [p["checked_by_you"] for p in state["pages"]] == [False, False]


async def test_the_reading_state_counts(world: dict[str, Any], admin: psycopg.Connection) -> None:
    fact(admin, world, page=2)
    admin.execute(
        "update app.pages set state = 'failed', state_reason = 'ocr_failed' where id = %s", (world["pages"][2],)
    )
    admin.execute("update app.cases set processing_state = 'reading' where id = %s", (world["case"],))
    response = await world["client"].get(f"{world['url']}/reading-state")
    assert response.status_code == 200 and "ocr_failed" not in response.text
    assert response.json() == {
        "enabled": True,
        "total": 2,
        "processed": 1,
        "pages_with_facts": 1,
        "complete": False,
        "pages": [
            {"page_no": 1, "state": "cut", "checked_by_you": False},
            {"page_no": 2, "state": "failed", "checked_by_you": False},
        ],
    }


async def test_nothing_changes_with_the_flag_off(
    world: dict[str, Any], admin: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await read(world)
    fid, rid = fact(admin, world), region(admin, world)
    monkeypatch.delenv("PIPELINE_PROGRESSIVE_READY")
    state = await world["client"].get(f"{world['url']}/reading-state")
    assert state.json() == {
        "enabled": False,
        "total": 0,
        "processed": 0,
        "pages_with_facts": 0,
        "complete": True,
        "pages": [],
    }
    assert (await world["client"].get(f"{world['url']}/pages/1/review")).status_code == 404
    for path, body in actions(world, fid, rid):
        assert (await world["client"].post(f"{world['url']}/{path}", json=body)).status_code == 404, path
    assert (await verify(world, admin, fid)).status_code == 200
    assert admin.execute(
        "select count(*) from app.processing_revisions where case_id = %s", (world["case"],)
    ).fetchone() == (0,)


async def test_the_other_reading_never_changes_a_fact_a_served_report_cites(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    case, page = world["case"], world["pages"][1]
    fid = add_fact(admin, case, page, status="verified", word_ids=["w1", "w2"])
    version = add_report_version(admin, case, version_no=7)
    paragraph = admin.execute(
        "insert into app.report_paragraphs (case_id, report_version_id, para_no, section, content_control_id, text)"
        " values (%s, %s, 1, 'opinion', 'cc1', %s) returning id",
        (case, version, b"sealed"),
    ).fetchone()
    assert paragraph is not None
    admin.execute(
        "insert into app.citations (case_id, report_version_id, paragraph_id, cite_no, fact_id, fact_version,"
        " value_snapshot, quote_verbatim, page_id) select %s, %s, %s, 1, id, version, %s, %s, page_id"
        " from app.facts where id = %s",
        (case, version, paragraph[0], b"sealed", b"sealed", fid),
    )
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("a" * 64, version))
    admin.execute("update app.report_versions set status = 'served' where id = %s", (version,))
    admin.execute(
        'update app.facts set needs_resolution = \'{conflict}\', conflict_word_ids = \'{"value": [["w3", "w4"]]}\''
        " where id = %s",
        (fid,),
    )
    body = {
        "result_hash": (await review(world))["result_hash"],
        "item": "conflict",
        "field": "value",
        "choice": "keep_other",
        "word_ids": ["w3", "w4"],
    }
    response = await world["client"].post(f"{world['url']}/facts/{fid}/resolve", json=body)
    assert response.status_code == 409 and response.json()["error"]["code"] == "served_use_supplementary"
    assert admin.execute("select value from app.facts where id = %s", (fid,)).fetchone() == ("9 ug/L",)
