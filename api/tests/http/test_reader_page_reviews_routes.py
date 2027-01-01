"""Slice B, ADR 0050: what the expert records about a page's states, behind `PIPELINE_PROGRESSIVE_READY`.

- `GET /v1/cases/{id}/reading-state`: counts and each page's state; `enabled: false` with the flag off.
- `GET /v1/cases/{id}/pages/{n}/review`: what is open on a page (423 until read).
- `POST .../pages/{n}/late-facts/acknowledge`, `.../facts/{fact_id}/resolve`,
  `.../pages/{n}/regions/{region_id}/disposition`, `.../pages/{n}/own-eyes`.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts.document_words import correction_purpose
from app.core.contracts.facts import citable_facts
from app.core.contracts.reading import PageReads
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.pipeline.paths import word_purpose
from app.features.reader import repo, review_repo
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.contracts import add_fact, add_report_version
from tests.support.focus import add_focus_version
from tests.support.packs import FIXTURE, LAUNCH
from tests.support.page_versions import read_body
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
    response = await w[client].post(f"{w['url']}/pages/{page}/read", json=read_body(w["case"], page, 5))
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
        "other_result_version": result_version(admin, second),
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


# --- review findings on P2b (docs/plans/pipeline-v4-briefs/P2b-fixes.md) ----------------------------


PATH_TO = {"cut": (), "extracted": ("words_available", "extracted"), "failed": ("failed",)}
PATH_TO["checked"] = (*PATH_TO["extracted"], "checked")


def move(admin: psycopg.Connection, page: uuid.UUID, state: str) -> None:
    for step in PATH_TO[state]:
        reason = "ocr_failed" if step == "failed" else None
        admin.execute("update app.pages set state = %s, state_reason = %s where id = %s", (step, reason, page))


def result_version(admin: psycopg.Connection, fid: uuid.UUID) -> int:
    row = admin.execute("select result_version from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    return int(row[0])


def stored(admin: psycopg.Connection, fid: uuid.UUID) -> tuple[Any, ...]:
    row = admin.execute(
        "select status, fields, word_ids, needs_resolution from app.facts where id = %s", (fid,)
    ).fetchone()
    assert row is not None
    return tuple(row)


def resolutions(admin: psycopg.Connection, fid: uuid.UUID) -> int:
    row = admin.execute("select count(*) from app.fact_resolutions where fact_id = %s", (fid,)).fetchone()
    assert row is not None
    return int(row[0])


async def settle(w: dict[str, Any], fid: uuid.UUID, page: int = 1, **body: Any) -> Any:
    body.setdefault("result_hash", (await review(w, page))["result_hash"])
    return await w["client"].post(f"{w['url']}/facts/{fid}/resolve", json=body)


def conflicted(
    admin: psycopg.Connection, w: dict[str, Any], status: str = "suggested", needs: tuple[str, ...] = ("conflict",)
) -> uuid.UUID:
    fid = add_fact(admin, w["case"], w["pages"][1], status=status, word_ids=["w1", "w2"])
    admin.execute(
        'update app.facts set needs_resolution = %s, field_word_ids = \'{"value": ["w1", "w2"]}\','
        ' conflict_word_ids = \'{"value": [["w3", "w4"]]}\' where id = %s',
        (list(needs), fid),
    )
    return fid


OTHER: dict[str, Any] = {"item": "conflict", "field": "value", "choice": "keep_other", "word_ids": ["w3", "w4"]}


async def test_keeping_the_other_reading_of_a_checked_fact_edits_it(
    world: dict[str, Any], admin: psycopg.Connection, aconn: psycopg.AsyncConnection
) -> None:
    await read(world)
    fid = conflicted(admin, world, status="verified")
    response = await settle(world, fid, **OTHER)
    assert response.status_code == 200, response.text
    status, _, word_ids, needs = stored(admin, fid)
    assert (status, sorted(word_ids), needs) == ("edited", ["w3", "w4"], [])
    assert [f.value for f in await citable_facts(aconn, world["case"], PageReads(), CRYPTO)] == ["7 ug/L"]
    assert admin.execute(
        "select action from app.fact_verifications where fact_id = %s order by at desc limit 1", (fid,)
    ).fetchone() == ("edit",)


async def test_a_checked_fact_with_another_note_is_told_to_deal_with_it_first(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    fid = conflicted(admin, world, status="verified", needs=("conflict", "late"))
    refused = await settle(world, fid, **OTHER)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "other_note_first"
    assert resolutions(admin, fid) == 0
    assert (await acknowledge(world)).status_code == 200
    response = await settle(world, fid, **OTHER)
    assert response.status_code == 200, response.text
    assert stored(admin, fid)[0] == "edited"


# The page reads "9 7 ug/L mg/L": the value was read as 9 or 7, its unit as ug/L or mg/L.
MEASURED = {"w1": "9", "w2": "7", "w3": "ug/L", "w4": "mg/L"}


async def measured(
    world: dict[str, Any],
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
    unit_conflict: bool = False,
    field_words: str = '{"value": ["w1"], "unit": ["w3"]}',
    page_words: dict[str, str] = MEASURED,
    cited: tuple[str, str] = ("w1", "w3"),
    others: dict[str, list[list[str]]] | None = None,
) -> tuple[dict[str, Any], uuid.UUID]:
    """A case under the fixture packs with one measured result read two ways."""
    expert = seed.person()
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=FIXTURE.case_row()
    )
    page = seed.page(case, seed.document(case), 1)
    for n, (word, text) in enumerate(page_words.items(), 1):
        sealed = await CRYPTO.encrypt(aconn, case, text.encode(), purpose=word_purpose(page, word))
        admin.execute(
            "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
            " select id, bundle_id, %s, %s, %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
            " from app.pages where id = %s",
            (n, word, sealed, page),
        )
    fid = uuid.uuid4()
    others = others or {"value": [["w2"]], **({"unit": [["w4"]]} if unit_conflict else {})}
    admin.execute(
        "insert into app.facts (id, case_id, page_id, kind, value, word_ids, fields, field_word_ids,"
        " conflict_word_ids, needs_resolution) values (%s, %s, %s, 'measurement', '9 ug/L', %s,"
        ' \'{"value": "9", "unit": "ug/L"}\', %s, %s, \'{conflict}\')',
        (fid, case, page, list(cited), field_words, json.dumps(others)),
    )
    w = {"case": case, "url": f"/v1/cases/{case}", "client": await client_for(expert)}
    await read(w)
    return w, fid


async def test_the_other_reading_changes_the_text_and_the_field_together(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await measured(world, seed, admin, aconn, client_for)
    response = await settle(w, fid, item="conflict", field="value", choice="keep_other", word_ids=["w2"])
    assert response.status_code == 200, response.text
    _, fields, word_ids, needs = stored(admin, fid)
    assert (fields, sorted(word_ids), needs) == ({"value": "7", "unit": "ug/L"}, ["w2", "w3"], [])
    assert (await verify(w, admin, fid)).json()["value"] == "7 ug/L"
    assert [f.value for f in await citable_facts(aconn, w["case"], PageReads(), CRYPTO)] == ["7 ug/L"]


@pytest.mark.parametrize("order", [("value", "unit"), ("unit", "value")])
async def test_two_fields_are_applied_together_after_the_last_answer(
    world: dict[str, Any],
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
    order: tuple[str, str],
) -> None:
    w, fid = await measured(world, seed, admin, aconn, client_for, unit_conflict=True)
    words = {"value": ["w2"], "unit": ["w4"]}
    first, second = order
    before = stored(admin, fid)
    response = await settle(w, fid, item="conflict", field=first, choice="keep_other", word_ids=words[first])
    assert response.status_code == 200, response.text
    assert stored(admin, fid) == before  # recorded, and nothing else changed
    seen = await review(w)
    assert [c["field"] for c in seen["items"][0]["conflicts"]] == [second]  # a settled field is not offered again
    again = await settle(w, fid, item="conflict", field=first, choice="keep_first")
    assert again.status_code == 409 and again.json()["error"]["code"] == "changed"
    response = await settle(w, fid, item="conflict", field=second, choice="keep_other", word_ids=words[second])
    assert response.status_code == 200, response.text
    _, fields, word_ids, needs = stored(admin, fid)
    assert (fields, sorted(word_ids), needs) == ({"value": "7", "unit": "mg/L"}, ["w2", "w4"], [])
    assert (await verify(w, admin, fid)).json()["value"] == "7 mg/L"


async def test_words_that_cannot_be_swapped_are_refused_when_chosen(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    shared = '{"value": ["w1"], "unit": ["w1", "w3"]}'  # the first reading's word also shows the unit
    w, fid = await measured(world, seed, admin, aconn, client_for, unit_conflict=True, field_words=shared)
    before = stored(admin, fid)
    refused = await settle(w, fid, item="conflict", field="value", choice="keep_other", word_ids=["w2"])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "cannot_swap"
    assert stored(admin, fid) == before and resolutions(admin, fid) == 0


async def test_a_note_about_facts_since_withdrawn_can_still_be_cleared(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    fid = fact(admin, world, "late")
    assert (await acknowledge(world)).status_code == 200
    admin.execute("update app.facts set withdrawn_reason = 'reread' where id = %s", (fid,))
    assert (await review(world))["new_information"] is True
    response = await acknowledge(world)
    assert response.status_code == 200, response.text
    assert (await review(world))["new_information"] is False


@pytest.mark.parametrize(
    ("processing", "page_state", "complete"),
    [("checking", "checked", False), ("reading", None, False), ("ready", "checked", True), (None, "cut", True)],
)
async def test_processing_is_complete_only_when_the_case_says_so(
    world: dict[str, Any], admin: psycopg.Connection, processing: str | None, page_state: str | None, complete: bool
) -> None:
    if page_state is None:  # no page cut yet
        admin.execute("delete from app.ocr_words where page_id = any(%s)", (list(world["pages"].values()),))
        admin.execute("delete from app.pages where id = any(%s)", (list(world["pages"].values()),))
    else:
        for page in world["pages"].values():
            move(admin, page, page_state)
    if processing:
        admin.execute("update app.cases set processing_state = %s where id = %s", (processing, world["case"]))
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert state["complete"] is complete


async def test_own_eyes_refuses_a_picture_replaced_while_it_was_fetched(
    world: dict[str, Any], admin: psycopg.Connection, storage: OnePicture, monkeypatch: pytest.MonkeyPatch
) -> None:
    await read(world)
    fetch = storage.get

    async def replaced(path: str) -> bytes:
        picture = await fetch(path)
        admin.execute("update app.pages set image_path = %s where id = %s", (IMAGE_PATH + ".new", world["pages"][1]))
        return picture

    monkeypatch.setattr(storage, "get", replaced)
    response = await own_eyes(world)
    assert response.status_code == 409 and response.json()["error"]["code"] == "changed"
    assert admin.execute(
        "select count(*) from app.own_eyes_checks where case_id = %s", (world["case"],)
    ).fetchone() == (0,)


async def test_a_look_at_one_part_is_not_a_check_of_the_whole_page(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    rid = region(admin, world)
    response = await own_eyes(world, region_id=str(rid))
    assert response.status_code == 200, response.text
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert [p["checked_by_you"] for p in state["pages"]] == [False, False]
    assert (await review(world))["regions"][0]["checked_by_you"] is True


@pytest.mark.parametrize("named_as", ["region_id", "region_ids"])
async def test_own_eyes_refuses_a_part_that_has_been_replaced(
    world: dict[str, Any], admin: psycopg.Connection, named_as: str
) -> None:
    await read(world)
    rid = region(admin, world)
    admin.execute("update app.page_regions set superseded_at = now() where id = %s", (rid,))
    named: dict[str, Any] = {named_as: str(rid) if named_as == "region_id" else [str(rid)]}
    response = await own_eyes(world, **named)
    assert response.status_code == 409 and response.json()["error"]["code"] == "changed"


async def test_the_server_says_which_pages_are_not_sorted(
    world: dict[str, Any], admin: psycopg.Connection, seed: Seed
) -> None:
    case = world["case"]
    document = seed.document(case)
    pages = {**world["pages"], **{n: seed.page(case, document, n) for n in (3, 4)}}
    version = add_focus_version(admin, case, 1, world["expert"])
    for n, state in ((1, "extracted"), (2, "extracted"), (4, "failed")):
        move(admin, pages[n], state)
    scored = add_entry(admin, case, pages[1], 1)
    add_entry(admin, case, pages[2], 1)  # extracted, not sorted yet
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, 'none', 1, '[]')",
        (scored, case, version),
    )
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert state["unsorted_pages"] == [2, 3]  # the failed page 4 has nothing left to sort


@pytest.mark.parametrize(("item", "choice"), [("incomplete", "complete_as_is"), ("possible_duplicate", "both_stand")])
async def test_the_other_answers_settle_too(
    world: dict[str, Any], admin: psycopg.Connection, item: str, choice: str
) -> None:
    await read(world)
    fid = fact(admin, world, item)
    extra: dict[str, Any] = {}
    if item == "possible_duplicate":
        other = fact(admin, world, item)
        admin.execute(
            "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
            (world["case"], fid, other),
        )
        extra = {"other_fact_id": str(other), "other_result_version": result_version(admin, other)}
    response = await settle(world, fid, item=item, choice=choice, **extra)
    assert response.status_code == 200, response.text
    assert stored(admin, fid)[3] == []
    if item == "possible_duplicate":
        assert stored(admin, other)[3] == []
        assert admin.execute(
            "select count(*) from app.fact_possible_duplicates where case_id = %s and resolved_at is null",
            (world["case"],),
        ).fetchone() == (0,)


async def test_a_change_to_the_other_of_a_pair_since_it_was_seen_is_409(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    await read(world)
    await read(world, page=2)
    first = fact(admin, world, "possible_duplicate")
    second = fact(admin, world, "possible_duplicate", page=2)
    admin.execute(
        "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
        (world["case"], first, second),
    )
    [pair] = (await review(world))["items"][0]["duplicates"]
    assert pair["result_version"] == result_version(admin, second)
    admin.execute("update app.facts set value = '8 ug/L' where id = %s", (second,))  # the system reads it again
    response = await settle(
        world,
        first,
        item="possible_duplicate",
        choice="same_record",
        other_fact_id=str(second),
        other_result_version=pair["result_version"],
    )
    assert response.status_code == 409 and response.json()["error"]["code"] == "changed"
    assert resolutions(admin, first) == 0


async def test_an_answer_that_does_not_fit_the_item_is_422_before_anything_else(
    world: dict[str, Any], admin: psycopg.Connection
) -> None:
    fid = fact(admin, world, "incomplete")  # the page is not read: the shape is still judged first
    body = {"result_hash": "0" * 64, "item": "incomplete", "choice": "both_stand"}
    assert (await world["client"].post(f"{world['url']}/facts/{fid}/resolve", json=body)).status_code == 422


@pytest.mark.parametrize("order", [("value", "unit"), ("unit", "value")])
async def test_a_result_read_twice_side_by_side_can_be_checked_after_both_answers(
    world: dict[str, Any],
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
    order: tuple[str, str],
) -> None:
    # The page reads "9 ug/L 7 mg/L": each reading is one unbroken run, so the expert can mark the result correct.
    w, fid = await measured(
        world,
        seed,
        admin,
        aconn,
        client_for,
        field_words='{"value": ["w1"], "unit": ["w2"]}',
        page_words={"w1": "9", "w2": "ug/L", "w3": "7", "w4": "mg/L"},
        cited=("w1", "w2"),
        others={"value": [["w3"]], "unit": [["w4"]]},
    )
    words = {"value": ["w3"], "unit": ["w4"]}
    for field in order:
        response = await settle(w, fid, item="conflict", field=field, choice="keep_other", word_ids=words[field])
        assert response.status_code == 200, response.text
    checked = await verify(w, admin, fid)
    assert checked.status_code == 200, checked.text
    assert (checked.json()["value"], checked.json()["fields"]) == ("7 mg/L", {"value": "7", "unit": "mg/L"})


# Second round of findings. From v4 a fact's words may be apart on the page: `measured` reads "9 7 ug/L mg/L" and
# cites "9" and "ug/L".


async def plain(
    world: dict[str, Any],
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
    value: str = "9 ug/L",
    status: str = "suggested",
) -> tuple[dict[str, Any], uuid.UUID]:
    """The measured result with nothing open, its words apart on the page."""
    w, fid = await measured(world, seed, admin, aconn, client_for)
    admin.execute(
        "update app.facts set needs_resolution = '{}', conflict_word_ids = '{}', value = %s where id = %s",
        (value, fid),
    )
    if status != "suggested":
        admin.execute("update app.facts set status = %s where id = %s", (status, fid))
    return w, fid


async def check(w: dict[str, Any], admin: psycopg.Connection, fid: uuid.UUID, path: str, **body: Any) -> Any:
    row = admin.execute("select version from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    return await w["client"].post(f"{w['url']}/facts/{fid}/{path}", json=body, headers={"if-match": etag(row[0])})


async def test_a_value_whose_words_are_apart_can_be_marked_correct(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for)
    response = await check(w, admin, fid, "verify", action="correct")
    assert response.status_code == 200, response.text


async def test_a_value_whose_words_are_apart_can_be_checked_in_a_set(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for)
    version = admin.execute("select version from app.facts where id = %s", (fid,)).fetchone()
    assert version is not None
    response = await w["client"].post(
        f"{w['url']}/pages/1/facts/check", json={"facts": [{"id": str(fid), "version": version[0]}]}
    )
    assert response.status_code == 200, response.text


async def test_undoing_not_right_on_a_words_apart_fact_asks_for_no_new_check(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for)
    assert (await check(w, admin, fid, "verify", action="correct")).status_code == 200
    assert (await check(w, admin, fid, "verify", action="not_right", reason="wrong_value")).status_code == 200
    response = await check(w, admin, fid, "undo")
    assert response.status_code == 200, response.text
    assert response.json()["needs_recheck"] is False


async def test_a_new_reading_does_not_flag_a_good_words_apart_fact(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for, status="verified")
    row = admin.execute("select page_id from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    await repo.flag_unsupported(aconn, CRYPTO, w["case"], row[0], ["w1"], world["expert"], except_fact=uuid.uuid4())
    assert admin.execute("select count(*) from app.fact_flags where fact_id = %s", (fid,)).fetchone() == (0,)


@pytest.mark.parametrize(
    "value",
    ["9 mg/L", "9", "ug/L 9"],
    ids=["a_word_not_cited", "a_cited_word_left_out", "another_order"],
)
async def test_a_value_that_is_not_all_its_cited_words_is_refused(
    world: dict[str, Any],
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
    value: str,
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for, value=value)
    assert (await check(w, admin, fid, "verify", action="correct")).status_code == 422


async def test_a_typed_change_still_needs_words_in_one_run(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await plain(world, seed, admin, aconn, client_for)
    response = await check(w, admin, fid, "verify", action="edit", new_value="9 ug/L", word_ids=["w1", "w3"])
    assert response.status_code == 422


async def test_a_swap_its_words_do_not_show_is_refused(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    words = {**MEASURED, "w2": "7\u202e"}  # a reading with a hidden character
    w, fid = await measured(world, seed, admin, aconn, client_for, page_words=words)
    before = stored(admin, fid)
    refused = await settle(w, fid, item="conflict", field="value", choice="keep_other", word_ids=["w2"])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "cannot_swap"
    assert stored(admin, fid) == before and resolutions(admin, fid) == 0


async def test_a_shared_word_is_judged_the_same_in_either_order(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    shared = '{"value": ["w1"], "unit": ["w1", "w3"]}'
    w, fid = await measured(world, seed, admin, aconn, client_for, unit_conflict=True, field_words=shared)
    first = await settle(w, fid, item="conflict", field="unit", choice="keep_other", word_ids=["w4"])
    assert first.status_code == 200, first.text
    refused = await settle(w, fid, item="conflict", field="value", choice="keep_other", word_ids=["w2"])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "cannot_swap"


async def test_a_refused_last_answer_lets_the_earlier_ones_be_chosen_again(
    world: dict[str, Any], seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    w, fid = await measured(world, seed, admin, aconn, client_for, unit_conflict=True)
    first = await settle(w, fid, item="conflict", field="value", choice="keep_other", word_ids=["w2"])
    assert first.status_code == 200, first.text
    row = admin.execute("select page_id from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    correction = uuid.uuid4()
    sealed = await CRYPTO.encrypt(aconn, w["case"], b"ng/L", purpose=correction_purpose(row[0], correction))
    admin.execute(
        "insert into app.word_corrections (id, page_id, word_ids, text, person_id) values (%s, %s, '{w3}', %s, %s)",
        (correction, row[0], sealed, world["expert"]),
    )
    refused = await settle(w, fid, item="conflict", field="unit", choice="keep_first")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "changed"
    assert resolutions(admin, fid) == 1
    offered = (await review(w))["items"][0]["conflicts"]
    assert sorted(c["field"] for c in offered) == ["unit", "value"]
    for field in ("value", "unit"):
        response = await settle(w, fid, item="conflict", field=field, choice="keep_first")
        assert response.status_code == 200, response.text
    assert stored(admin, fid)[3] == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("none", None),
        ("scoring", [2, 3]),
        ("failed", [2, 3]),
        ("ready", [2, 3]),
        ("idle", [1, 2, 3]),  # nothing has ever been sorted
    ],
)
async def test_unsorted_lists_only_pages_not_sorted_yet_whatever_the_sort_is_doing(
    world: dict[str, Any], admin: psycopg.Connection, seed: Seed, status: str, expected: list[int] | None
) -> None:
    case = world["case"]
    document = seed.document(case)
    pages = {**world["pages"], **{n: seed.page(case, document, n) for n in (3, 4)}}
    for n, state in ((1, "extracted"), (2, "extracted"), (4, "failed")):
        move(admin, pages[n], state)
    scored = add_entry(admin, case, pages[1], 1)
    add_entry(admin, case, pages[2], 1)
    if status != "none":
        version = add_focus_version(admin, case, 1, world["expert"])
        if status != "idle":
            admin.execute(
                "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
                " values (%s, %s, %s, 'none', 1, '[]')",
                (scored, case, version),
            )
        if status in ("scoring", "failed"):
            admin.execute("insert into app.jobs (case_id, kind) values (%s, 'score_focus')", (case,))
            if status == "failed":
                for step in ("running", "failed"):
                    admin.execute("update app.jobs set status = %s where case_id = %s", (step, case))
    state = (await world["client"].get(f"{world['url']}/reading-state")).json()
    assert state.get("unsorted_pages") == expected


async def test_an_own_look_holds_the_page_whoever_takes_it(
    world: dict[str, Any], admin: psycopg.Connection, admin_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await read(world)
    await read(world, client="helper")
    add = review_repo.add_own_eyes
    held: list[bool] = []

    async def probe(*args: Any) -> None:
        async with await psycopg.AsyncConnection.connect(admin_dsn) as other:
            try:
                await other.execute(
                    "select 1 from app.pages where id = %s for no key update nowait", (world["pages"][1],)
                )
                held.append(False)
            except psycopg.errors.LockNotAvailable:
                held.append(True)
            await other.rollback()
        await add(*args)

    monkeypatch.setattr(review_repo, "add_own_eyes", probe)
    response = await own_eyes(world, client="helper")
    assert response.status_code == 200, response.text
    assert held == [True]
