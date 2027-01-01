"""Signing against the page manifest (`PIPELINE_PROGRESSIVE_READY`, ADR 0050 section 4, decision 0039): the final
check stores the revision it ran on; signing refuses another one, or anything still open; the statement of what was
reviewed is made from the manifest; and with the flag off nothing changes."""

# ruff: noqa: F811 - the signing tests' fixtures are imported by name
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from app.core.contracts.page_states import record_revision
from app.features.report import manifest as manifests
from app.features.report.assemble import PARAGRAPH_PURPOSE
from tests.fixtures.report.manifest import check_page, needs, own_eyes, processed
from tests.fixtures.report.world import CRYPTO, Reads, World
from tests.http.test_report_sign import (  # noqa: F401 - fixtures
    SIGN,
    aconn,
    app,
    code,
    combo,
    newest,
    reads,
    ready,
    services,
    steps,
    storage,
    worker_db,
    world,
)
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio

Steps = dict[str, Callable[[], Any]]


@pytest.fixture
def flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "true")


@pytest.fixture
async def checked(flag: None, ready: World, admin: psycopg.Connection, steps: Steps) -> World:
    """A case fully processed, with page 3 failed and checked by eye, its draft rebuilt and checked."""
    processed(admin, ready, failed=(3,))
    own_eyes(admin, ready.case, ready.pages[2], ready.expert, "partly_legible")
    await steps["build"]()
    run = await steps["check"]()
    assert run["ready"] is True, run
    assert run["processing"]["open"] == []
    return ready


def manifest_rows(admin: psycopg.Connection, case: uuid.UUID) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select report_version_id, revision_number, manifest_hash, manifest_rows from app.report_page_manifests"
        " where case_id = %s",
        (case,),
    ).fetchall()


async def scope(aconn: psycopg.AsyncConnection, admin: psycopg.Connection, case: uuid.UUID) -> list[str]:
    rows = admin.execute(
        "select text from app.report_paragraphs where report_version_id = %s and section = 'review_scope'"
        " order by para_no",
        (newest(admin, case)["id"],),
    ).fetchall()
    return [(await CRYPTO.decrypt(aconn, case, bytes(t), purpose=PARAGRAPH_PURPOSE)).decode() for (t,) in rows]


async def test_signing_records_the_revision_and_hash(
    client_for: ClientFor, checked: World, admin: psycopg.Connection
) -> None:
    client = await client_for(checked.expert)
    run = (await client.get(checked.url("report/final-check/latest"))).json()
    assert (await client.post(checked.url("report/sign"), json=SIGN)).status_code == 200
    [(version, number, digest, rows)] = manifest_rows(admin, checked.case)
    assert (version, number) == (newest(admin, checked.case)["id"], run["processing"]["revision"])
    stored = admin.execute(
        "select processing_revision, manifest_hash from app.final_check_runs where case_id = %s"
        " order by at desc, created_at desc limit 1",
        (checked.case,),
    ).fetchone()
    assert stored == (number, digest)
    assert [r["page_no"] for r in rows] == [1, 2, 3]


async def test_the_statement_matches_the_manifest_counts(
    checked: World,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    api_dsn: str,
    reads: Reads,
) -> None:
    async with await psycopg.AsyncConnection.connect(api_dsn) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(checked.expert),))
        found = await manifests.build_manifest(conn, checked.case, reads=reads, crypto=CRYPTO)
    said = await scope(aconn, admin, checked.case)
    assert said == manifests.statement_lines(found, "en")
    text = " ".join(said)
    assert "3 pages" in text and "processed 2 pages" in text and "I have read 3 pages" in text
    assert "could not be processed automatically: 3" in text
    assert "partly legible: 3" in text


async def test_signing_on_an_old_revision_is_409_and_signs_nothing(
    client_for: ClientFor,
    checked: World,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
) -> None:
    await record_revision(aconn, checked.case)
    client = await client_for(checked.expert)
    run = (await client.get(checked.url("report/final-check/latest"))).json()
    assert run["current"] is False and run["ready"] is False
    resp = await client.post(checked.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "processing_changed"
    assert newest(admin, checked.case)["status"] == "draft" and manifest_rows(admin, checked.case) == []


async def test_a_page_changed_between_check_and_signature_cannot_slip_through(
    client_for: ClientFor, checked: World, admin: psycopg.Connection, admin_dsn: str
) -> None:
    client = await client_for(checked.expert)
    async with await psycopg.AsyncConnection.connect(admin_dsn) as other:
        await record_revision(other, checked.case)  # holds the case's revision lock until the commit
        signing = asyncio.create_task(client.post(checked.url("report/sign"), json=SIGN))
        waiting = "select count(*) from pg_locks where locktype = 'advisory' and not granted"
        for _ in range(500):  # until signing queues for the lock
            row = admin.execute(waiting).fetchone()
            if signing.done() or (row and row[0]):
                break
            await asyncio.sleep(0.02)
        assert not signing.done()  # it waits for the change rather than sign around it
        await other.commit()
        resp = await signing
    assert resp.status_code == 409 and code(resp) == "processing_changed"
    assert newest(admin, checked.case)["status"] == "draft" and manifest_rows(admin, checked.case) == []


async def test_anything_open_refuses_the_signature_and_is_listed(
    client_for: ClientFor,
    ready: World,
    admin: psycopg.Connection,
    steps: Steps,
    flag: None,
) -> None:
    for page in ready.pages:
        check_page(admin, page)
    admin.execute("update app.cases set processing_state = 'checking' where id = %s", (ready.case,))  # not `ready`
    await steps["build"]()
    run = await steps["check"]()
    assert run["ready"] is False
    assert [i["code"] for i in run["processing"]["open"]] == ["processing_incomplete"]
    resp = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "not_signable"
    assert manifest_rows(admin, ready.case) == []


async def test_an_open_item_that_appears_without_a_revision_still_refuses(
    client_for: ClientFor, checked: World, admin: psycopg.Connection
) -> None:
    needs(admin, checked.plan, "conflict")
    resp = await (await client_for(checked.expert)).post(checked.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "citation_problems"
    assert manifest_rows(admin, checked.case) == []


async def test_a_served_report_keeps_its_manifest_unchanged(
    client_for: ClientFor, checked: World, admin: psycopg.Connection
) -> None:
    client = await client_for(checked.expert)
    assert (await client.post(checked.url("report/sign"), json=SIGN)).status_code == 200
    version = newest(admin, checked.case)["id"]
    served = await client.post(
        checked.url(f"report/versions/{version}/serve"), json={"served_on": "2026-03-01", "sent_via": "post"}
    )
    assert served.status_code == 200, served.text
    before = manifest_rows(admin, checked.case)
    own_eyes(admin, checked.case, checked.pages[0], checked.expert)
    for sql in ("update app.report_page_manifests set revision_number = 9", "delete from app.report_page_manifests"):
        with pytest.raises(psycopg.Error, match="append-only"):
            admin.execute(f"{sql} where case_id = %s", (checked.case,))
    assert manifest_rows(admin, checked.case) == before


async def test_nothing_changes_with_the_flag_off(
    client_for: ClientFor,
    ready: World,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
) -> None:
    client = await client_for(ready.expert)
    run = (await client.get(ready.url("report/final-check/latest"))).json()
    assert run["processing"] is None and run["ready"] is True
    assert await scope(aconn, admin, ready.case) == []
    assert (await client.post(ready.url("report/sign"), json=SIGN)).status_code == 200  # no page is processed
    assert manifest_rows(admin, ready.case) == []
