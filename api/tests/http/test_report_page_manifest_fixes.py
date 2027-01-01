"""The review findings on the page manifest (P2c fixes): a case never processed progressively behaves as with the
flag off; the gate is repeated at the seal; the run stores the revision it started on; an assistant's view; and a
failed page the named expert checked by eye."""

# ruff: noqa: F811 - the signing tests' fixtures are imported by name
from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.page_states import record_revision
from app.features.report import jobs, routes_sign
from tests.fixtures.report.focus import serve_page
from tests.fixtures.report.manifest import own_eyes, processed
from tests.fixtures.report.world import Reads, World
from tests.http.test_report_page_manifest_signing import (  # noqa: F401 - fixtures
    Steps,
    checked,
    flag,
    manifest_rows,
    scope,
)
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


def outcomes(run: dict[str, Any]) -> list[tuple[str, str, int]]:
    return [(r["key"], r["outcome"], r["count"]) for r in run["results"]]


def snapshots(admin: psycopg.Connection, case: uuid.UUID) -> int:
    row = admin.execute("select count(*) from app.report_snapshots where case_id = %s", (case,)).fetchone()
    assert row is not None
    return int(row[0])


async def test_a_case_never_processed_progressively_is_as_with_the_flag_off(
    client_for: ClientFor,
    ready: World,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    steps: Steps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    off = await steps["check"]()
    said = await scope(aconn, admin, ready.case)
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "true")
    await steps["build"]()
    on = await steps["check"]()
    assert (on["ready"], on["processing"], on["current"]) == (True, None, True)
    assert outcomes(on) == outcomes(off)
    assert await scope(aconn, admin, ready.case) == said
    resp = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert resp.status_code == 200, resp.text
    assert manifest_rows(admin, ready.case) == []


@pytest.mark.parametrize(("change", "refusal"), [("state", "not_signable"), ("own_eyes", "processing_changed")])
async def test_a_change_between_the_gate_and_the_seal_signs_and_stores_nothing(
    client_for: ClientFor,
    checked: World,
    admin: psycopg.Connection,
    admin_dsn: str,
    storage: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    refusal: str,
) -> None:
    real_figures = routes_sign.printed_figures  # type: ignore[attr-defined]  # the name the route calls
    real_put = storage.put
    written: list[str] = []

    async def changed_meanwhile(*args: Any) -> Any:  # the gate has passed; the slow steps are under way
        with psycopg.connect(admin_dsn, autocommit=True) as other:
            other.execute("set statement_timeout = '5s'")
            if change == "state":
                other.execute("update app.cases set processing_state = 'checking' where id = %s", (checked.case,))
            else:
                own_eyes(other, checked.case, checked.pages[0], checked.assistant)
        return await real_figures(*args)

    async def put(path: str, data: bytes) -> None:
        written.append(path)
        await real_put(path, data)

    monkeypatch.setattr(routes_sign, "printed_figures", changed_meanwhile)
    monkeypatch.setattr(storage, "put", put)
    before = snapshots(admin, checked.case)
    resp = await (await client_for(checked.expert)).post(checked.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == refusal, resp.text
    assert newest(admin, checked.case)["status"] == "draft"
    assert manifest_rows(admin, checked.case) == [] and snapshots(admin, checked.case) == before
    for path in written:
        with pytest.raises(Exception):  # noqa: B017, PT011 - whatever the store raises for a missing file
            await storage.get(path)


async def test_a_change_during_the_final_check_leaves_its_result_out_of_date(
    client_for: ClientFor,
    checked: World,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    steps: Steps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = jobs.run_checks  # type: ignore[attr-defined]  # the name the job calls

    async def changed_meanwhile(inputs: Any) -> Any:
        found = await real(inputs)
        await record_revision(aconn, checked.case)
        return found

    monkeypatch.setattr(jobs, "run_checks", changed_meanwhile)
    run = await steps["check"]()
    assert (run["current"], run["ready"]) == (False, False)


async def test_an_assistant_does_not_see_a_current_check_as_out_of_date(
    client_for: ClientFor,
    checked: World,
    admin: psycopg.Connection,
    reads: Reads,
    steps: Steps,
) -> None:
    reads.rows.discard((checked.case, checked.pages[2], 3, checked.expert))
    serve_page(admin, checked.pages[2], checked.expert)  # opened, which only the expert can see
    await steps["build"]()
    assert (await steps["check"]())["current"] is True
    client = await client_for(checked.assistant)
    run = (await client.get(checked.url("report/final-check/latest"))).json()
    assert run["current"] is True, run


@pytest.mark.parametrize(("who", "signs"), [("expert", True), ("assistant", False)])
async def test_a_failed_page_the_named_expert_checked_by_eye_does_not_block_signing(
    client_for: ClientFor,
    ready: World,
    admin: psycopg.Connection,
    reads: Reads,
    steps: Steps,
    flag: None,
    who: str,
    signs: bool,
) -> None:
    processed(admin, ready, failed=(3,))
    admin.execute("update app.pages set unreadable = true where id = %s", (ready.pages[2],))
    reads.rows.discard((ready.case, ready.pages[2], 3, ready.expert))  # it could not be read or typed in
    own_eyes(admin, ready.case, ready.pages[2], getattr(ready, who), "illegible")
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is signs, [r for r in run["results"] if r["outcome"] == "failed"]
    resp = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert resp.status_code == (200 if signs else 409), resp.text


async def test_a_check_by_eye_after_the_final_check_sends_the_expert_back_to_it(
    client_for: ClientFor, checked: World, admin: psycopg.Connection
) -> None:
    own_eyes(admin, checked.case, checked.pages[0], checked.assistant)  # the page changes, the revision does not
    resp = await (await client_for(checked.expert)).post(checked.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "final_check_needed", resp.text
    assert newest(admin, checked.case)["status"] == "draft"


@pytest.mark.parametrize("step", ["second_file", "seal"])
async def test_a_signature_that_breaks_half_way_leaves_no_signed_file(
    client_for: ClientFor,
    checked: World,
    admin: psycopg.Connection,
    storage: Any,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    real_put = storage.put
    written: list[str] = []

    async def put(path: str, data: bytes) -> None:
        if step == "second_file" and written:
            raise OSError("synthetic")
        written.append(path)
        await real_put(path, data)

    def fails(*args: Any) -> str:
        raise OSError("synthetic")

    monkeypatch.setattr(storage, "put", put)
    if step == "seal":
        monkeypatch.setattr(routes_sign, "version_hash", fails)
    client = await client_for(checked.expert)
    try:
        assert (await client.post(checked.url("report/sign"), json=SIGN)).status_code == 500
    except OSError:
        pass  # the test client may raise what the server would answer with a 500
    assert newest(admin, checked.case)["status"] == "draft" and written
    for path in written:
        with pytest.raises(Exception):  # noqa: B017, PT011 - whatever the store raises for a missing file
            await storage.get(path)
