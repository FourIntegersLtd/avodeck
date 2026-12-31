"""The user's choice of focused review over HTTP (decision 0039, amended), beneath the staff flag `focus_filter`.

- `GET/PUT /v1/me/focus-default`: the person's own account default. Shown only while the flag is on for
  them (`available`);
  the PUT answers 404 while it is off. No step-up: this is not sign, send, export, delete or a retention change.
- `GET /v1/cases/{case_id}/focus-choice`: what slices read: whether the flag is on for the case's named expert, the
  case's own choice, the expert's account default and the resolved answer (`on`). Anyone who can see the case's
  content reads it; anyone else gets 404 (rule 9).
- `require_focus_on`: a route dependency that answers 404 until focused review is on for the case.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from fastapi import Depends, FastAPI

from app.core.contracts import focus
from app.core.db import Database
from app.core.http import router
from app.main import mount
from tests.support.db import ClientFor, scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert, viewer, outsider = (seed.person() for _ in range(3))
    org = seed.org(kind="team", members={expert: "expert", viewer: "expert"})
    seed.org(kind="personal", members={outsider: "owner"})
    case = seed.case(org, expert, status="active", members={viewer: "viewer"})
    return {"expert": expert, "viewer": viewer, "outsider": outsider, "case": case}


async def test_signed_out_is_401(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(None)
    assert (await client.get("/v1/me/focus-default")).status_code == 401
    assert (await client.put("/v1/me/focus-default", json={"enabled": True})).status_code == 401
    assert (await client.get(f"/v1/cases/{world['case']}/focus-choice")).status_code == 401


async def test_the_account_default_is_hidden_until_the_flag_is_on_for_the_person(
    client_for: ClientFor, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get("/v1/me/focus-default")).json() == {"available": False, "enabled": False}
    assert (await client.put("/v1/me/focus-default", json={"enabled": True})).status_code == 404
    seed.flag("focus_filter", "person", world["expert"])
    assert (await client.get("/v1/me/focus-default")).json() == {"available": True, "enabled": False}


async def test_a_person_sets_and_reads_their_own_default_without_step_up(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    seed.flag("focus_filter", "person", world["expert"])
    client = await client_for(world["expert"], aal="aal1")  # not stepped up
    resp = await client.put("/v1/me/focus-default", json={"enabled": True})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"available": True, "enabled": True}
    assert (await client.get("/v1/me/focus-default")).json() == {"available": True, "enabled": True}
    stored = admin.execute("select focus_review_default from app.people where id = %s", (world["expert"],))
    assert stored.fetchone() == (True,)
    assert (await (await client_for(world["viewer"])).get("/v1/me/focus-default")).json()["enabled"] is False
    assert (await client.put("/v1/me/focus-default", json={"enabled": "maybe"})).status_code == 422
    assert (await client.put("/v1/me/focus-default", json={"enabled": False})).json()["enabled"] is False


async def test_the_case_answer_gives_the_parts_and_the_resolved_value(
    client_for: ClientFor, seed: Seed, admin: psycopg.Connection, api_db: Database, world: dict[str, uuid.UUID]
) -> None:
    path = f"/v1/cases/{world['case']}/focus-choice"
    client = await client_for(world["viewer"])
    made_at = (await client.get(path)).json()["set_at"]
    assert made_at is not None  # saved with the case
    assert (await client.get(path)).json() == {
        "available": False,
        "case_choice": False,
        "account_default": False,
        "on": False,
        "set_by": str(world["expert"]),
        "set_at": made_at,
    }
    seed.flag("focus_filter", "person", world["expert"])
    admin.execute("update app.people set focus_review_default = true where id = %s", (world["expert"],))
    body = (await client.get(path)).json()  # the expert's default does not move a case already made (BLOCKS-002)
    assert (body["available"], body["case_choice"], body["account_default"], body["on"]) == (True, False, True, False)
    async with api_db.request(scope_for(world["expert"])) as conn:
        await focus.set_case_choice(conn, world["case"], True)
    body = (await client.get(path)).json()  # the expert's flag and the case's row count for the viewer too
    assert (body["available"], body["case_choice"], body["account_default"], body["on"]) == (True, True, True, True)
    assert body["set_by"] == str(world["expert"]) and body["set_at"] is not None


async def test_someone_with_no_access_to_the_case_gets_404(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(world["outsider"])
    assert (await client.get(f"/v1/cases/{world['case']}/focus-choice")).status_code == 404
    assert (await client.get(f"/v1/cases/{uuid.uuid4()}/focus-choice")).status_code == 404


async def test_a_route_behind_the_user_choice_is_404_until_it_is_on_for_the_case(
    app: FastAPI, client_for: ClientFor, seed: Seed, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    gated = router(prefix="/v1/cases", tags=["test"])

    @gated.get("/{case_id}/zz-focused", dependencies=[Depends(focus.require_focus_on)])
    async def zz_focused(case_id: uuid.UUID) -> dict[str, bool]:
        return {"ok": True}

    mount(app, gated)
    client = await client_for(world["expert"])
    path = f"/v1/cases/{world['case']}/zz-focused"
    admin.execute("update app.focus_case_choices set enabled = true where case_id = %s", (world["case"],))
    assert (await client.get(path)).status_code == 404  # the choice is on but the staff flag is off
    seed.flag("focus_filter", "person", world["expert"])
    assert (await client.get(path)).status_code == 200
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    assert (await client.get(path)).status_code == 404  # the flag is on but the case's choice is off
    assert (await (await client_for(world["outsider"])).get(path)).status_code == 404
