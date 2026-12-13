"""`POST /v1/support/bug-reports` (permissions.md "Avodeck staff"): current staff only, MFA this session,
CSRF and an Idempotency-Key; the cleaned report goes to the triage relay and the audit trail keeps its id and
screenshot count only."""

from __future__ import annotations

import base64
import json
import logging
import uuid
from collections.abc import Callable

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

URL = "/v1/support/bug-reports"
RELAY = "https://relay.test/report"
MESSAGE = "The search for jane@example.test does nothing"
SHOT = {"type": "image/png", "data": base64.b64encode(b"\x89PNG\r\n\x1a\nrest").decode()}


@pytest.fixture
def staff(seed: Seed) -> uuid.UUID:
    person = seed.person(full_name="Support")
    seed.support_staff(person)
    return person


@pytest.fixture(autouse=True)
def _relay_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_WEBHOOK_URL", RELAY)
    monkeypatch.setenv("TRIAGE_WEBHOOK_SECRET", "zz-secret")


def relay(app: FastAPI, answer: Callable[[httpx.Request], httpx.Response] | None = None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request) if answer else httpx.Response(202)

    app.state.triage_transport = httpx.MockTransport(handle)
    return seen


def key() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


def audited(admin: psycopg.Connection, person: uuid.UUID) -> list[tuple[str, str]]:
    return admin.execute(
        "select action, target from app.audit_log where person_id = %s order by seq", (person,)
    ).fetchall()


async def test_the_relay_gets_the_cleaned_report_with_the_secret(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, admin: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    caplog.set_level(logging.INFO)
    seen = relay(app)
    body = {"message": MESSAGE, "page": "/support", "screenshots": [SHOT], "no_patient_data": True}
    resp = await (await client_for(staff)).post(URL, json=body, headers=key())
    assert (resp.status_code, resp.json()) == (200, {"ok": True})
    [sent] = seen
    assert (str(sent.url), sent.method) == (RELAY, "POST")
    assert sent.headers["authorization"] == "Bearer zz-secret"
    assert sent.headers["content-type"] == "application/json"
    payload = json.loads(sent.content)
    report_id = uuid.UUID(payload.pop("id"))
    assert payload == {
        "title": "Support bug report",
        "kind": "bug",
        "message": "The search for [email] does nothing",
        "app": "web",
        "details": {"page": "/support"},
        "autofix": True,
        "screenshots": [SHOT],
    }
    assert audited(admin, staff) == [("support.bug_report_sent", f"report:{report_id}/kind:bug/screenshots:1")]
    assert "does nothing" not in caplog.text and SHOT["data"] not in caplog.text


async def test_a_feature_request_relays_its_kind_and_title(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, admin: psycopg.Connection
) -> None:
    seen = relay(app)
    resp = await (await client_for(staff)).post(URL, json={"message": MESSAGE, "kind": "feature"}, headers=key())
    assert resp.status_code == 200
    payload = json.loads(seen[0].content)
    assert (payload["kind"], payload["title"]) == ("feature", "Staff feature request")
    assert audited(admin, staff) == [("support.bug_report_sent", f"report:{payload['id']}/kind:feature/screenshots:0")]


async def test_a_repeat_with_the_same_key_sends_once(client_for: ClientFor, staff: uuid.UUID, app: FastAPI) -> None:
    seen = relay(app)
    client, headers = await client_for(staff), key()
    for _ in range(2):
        assert (await client.post(URL, json={"message": MESSAGE}, headers=headers)).status_code == 200
    assert len(seen) == 1


async def test_someone_who_is_not_staff_gets_404(client_for: ClientFor, seed: Seed, app: FastAPI) -> None:
    seen = relay(app)
    resp = await (await client_for(seed.person())).post(URL, json={"message": MESSAGE}, headers=key())
    assert resp.status_code == 404
    assert seen == []


async def test_staff_without_mfa_are_asked_for_it(client_for: ClientFor, staff: uuid.UUID, app: FastAPI) -> None:
    seen = relay(app)
    client = await client_for(staff, aal="aal1", mfa_age=None)
    resp = await client.post(URL, json={"message": MESSAGE}, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (403, "mfa_required")
    assert seen == []


async def test_it_needs_the_csrf_token_and_an_idempotency_key(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI
) -> None:
    seen = relay(app)
    no_csrf = await (await client_for(staff, csrf=False)).post(URL, json={"message": MESSAGE}, headers=key())
    assert (no_csrf.status_code, no_csrf.json()["error"]["code"]) == (403, "csrf_required")
    assert (await (await client_for(staff)).post(URL, json={"message": MESSAGE})).status_code == 422
    assert seen == []


async def test_screenshots_without_the_tick_are_refused(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, admin: psycopg.Connection
) -> None:
    seen = relay(app)
    body = {"message": MESSAGE, "screenshots": [SHOT]}
    resp = await (await client_for(staff)).post(URL, json=body, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (422, "screenshots_need_confirmation")
    assert seen == [] and audited(admin, staff) == []


@pytest.mark.parametrize(
    "body",
    [
        {"message": "too short"},
        {"message": "x" * 5001},
        {"message": MESSAGE, "page": "/" * 501},
        {"message": MESSAGE, "app": "ios"},
        {"message": MESSAGE, "kind": "idea"},
        {"message": MESSAGE, "screenshots": [SHOT] * 4, "no_patient_data": True},
    ],
)
async def test_the_body_is_bounded(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, body: dict[str, object]
) -> None:
    seen = relay(app)
    assert (await (await client_for(staff)).post(URL, json=body, headers=key())).status_code == 422
    assert seen == []


async def test_with_no_relay_set_it_answers_ok_and_calls_nothing(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, admin: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.delenv("TRIAGE_WEBHOOK_URL")
    seen = relay(app)
    resp = await (await client_for(staff)).post(URL, json={"message": MESSAGE}, headers=key())
    assert (resp.status_code, resp.json()) == (200, {"ok": True})
    assert seen == [] and audited(admin, staff) == []


def _down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no route", request=request)


@pytest.mark.parametrize("answer", [lambda _: httpx.Response(500), lambda _: httpx.Response(302), _down])
async def test_a_relay_that_does_not_take_it_is_502(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, admin: psycopg.Connection,
    answer: Callable[[httpx.Request], httpx.Response], caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    relay(app, answer)
    resp = await (await client_for(staff)).post(URL, json={"message": MESSAGE}, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (502, "bug_report_not_sent")
    assert audited(admin, staff) == []
    assert "does nothing" not in caplog.text


async def test_a_relay_with_no_secret_is_502_and_nothing_leaves(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRIAGE_WEBHOOK_SECRET")
    seen = relay(app)
    resp = await (await client_for(staff)).post(URL, json={"message": MESSAGE}, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (502, "bug_report_not_sent")
    assert seen == []


async def test_three_screenshots_of_the_largest_size_go_through(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI
) -> None:
    seen = relay(app)
    biggest = b"\x89PNG\r\n\x1a\n".ljust(2 * 1024 * 1024, b"\0")
    shots = [{"type": "image/png", "data": base64.b64encode(biggest).decode()}] * 3
    body = {"message": "x" * 5000, "screenshots": shots, "no_patient_data": True}
    assert (await (await client_for(staff)).post(URL, json=body, headers=key())).status_code == 200
    assert len(seen) == 1


async def test_a_body_over_the_cap_is_refused_before_it_is_parsed(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI
) -> None:
    seen = relay(app)
    body = {"message": "x" * (9 * 1024 * 1024)}
    resp = await (await client_for(staff)).post(URL, json=body, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (413, "body_too_large")
    assert seen == []


async def test_a_screenshot_string_over_two_mebibytes_is_refused_by_the_schema(
    client_for: ClientFor, staff: uuid.UUID, app: FastAPI
) -> None:
    seen = relay(app)
    body = {"message": MESSAGE, "screenshots": [SHOT | {"data": "A" * 2_796_205}], "no_patient_data": True}
    resp = await (await client_for(staff)).post(URL, json=body, headers=key())
    assert (resp.status_code, resp.json()["error"]["code"]) == (422, "invalid")
    assert seen == []


async def test_a_retry_after_a_timeout_reaches_the_relay_with_the_same_id(
    client_for: ClientFor, staff: uuid.UUID, seed: Seed, app: FastAPI
) -> None:
    times_out = [True]

    def answer(request: httpx.Request) -> httpx.Response:
        if times_out and times_out.pop():
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(202)

    seen = relay(app, answer)
    other = seed.person(full_name="Other support")
    seed.support_staff(other)
    client, headers = await client_for(staff), key()
    body = {"message": MESSAGE}
    assert (await client.post(URL, json=body, headers=headers)).status_code == 502
    assert (await client.post(URL, json=body, headers=headers)).status_code == 200
    assert (await client.post(URL, json=body, headers=key())).status_code == 200
    assert (await (await client_for(other)).post(URL, json=body, headers=headers)).status_code == 200
    first, retry, new_key, other_person = [json.loads(r.content)["id"] for r in seen]
    assert first == retry
    assert len({first, new_key, other_person}) == 3
