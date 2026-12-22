"""Screen 02 after the 22 Dec 2026 audit (U-001, U-018): the professions and registration bodies on offer
come from the packs, an unknown profession is refused by name, and a role cannot start in the future."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest

from tests.http.test_setup_profile_routes import app, cell_region, expert, storage  # noqa: F401
from tests.support.db import ClientFor
from tests.support.packs import FIXTURE

pytestmark = pytest.mark.anyio


async def test_the_profile_offers_the_packs_professions(client_for: ClientFor, expert: uuid.UUID) -> None:  # noqa: F811
    client = await client_for(expert)
    bodies = FIXTURE.raw("jurisdiction", "pack.yaml")["registration_bodies"]
    got = (await client.get("/v1/me/profile")).json()["professions"]
    assert got == [{"code": k, "registration_bodies": v} for k, v in bodies.items()]


async def test_an_unknown_profession_is_refused_by_name(client_for: ClientFor, expert: uuid.UUID) -> None:  # noqa: F811
    client = await client_for(expert)
    tag = (await client.get("/v1/me/profile")).headers["etag"]
    resp = await client.patch("/v1/me/profile", json={"profession": "not_one"}, headers={"if-match": tag})
    assert resp.status_code == 422
    assert resp.json()["error"]["fields"] == ["profession"]


async def test_a_role_cannot_start_in_the_future(client_for: ClientFor, expert: uuid.UUID) -> None:  # noqa: F811
    client = await client_for(expert)
    later = (date.today() + timedelta(days=30)).isoformat()
    body = {"specialty": "zz-specialty", "role_title": "Practitioner", "started_on": later}
    refused = await client.post("/v1/me/roles", json=body)
    assert refused.status_code == 422
    assert refused.json()["error"]["fields"] == ["started_on"]
    made = await client.post("/v1/me/roles", json={**body, "started_on": "2020-01-01"})
    moved = await client.patch(
        f"/v1/me/roles/{made.json()['id']}", json={"started_on": later}, headers={"if-match": made.headers["etag"]}
    )
    assert moved.status_code == 422
