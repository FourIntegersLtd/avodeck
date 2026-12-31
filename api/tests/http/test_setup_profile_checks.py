"""Screen 02 after the 23 Dec 2026 re-audit (N-040): an empty save says what is needed and saves nothing,
and a registration number is checked against the form the pack gives for the chosen body (no form is
written in code; a pack that gives none accepts any number)."""

from __future__ import annotations

import uuid

import pytest

from app.core.packs import default_library
from tests.http.test_setup_profile_routes import app, cell_region, expert, storage  # noqa: F401
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


async def test_saving_an_empty_profile_is_refused_and_saves_nothing(
    client_for: ClientFor,
    expert: uuid.UUID,  # noqa: F811
) -> None:
    client = await client_for(expert)
    first = await client.get("/v1/me/profile")
    resp = await client.patch("/v1/me/profile", json={}, headers={"if-match": first.headers["etag"]})
    assert resp.status_code == 422, resp.text
    wanted = [f for f in ("full_name", "registration_number") if not first.json()[f]] + ["specialties"]
    assert resp.json()["error"]["fields"] == wanted
    assert (await client.get("/v1/me/profile")).headers["etag"] == first.headers["etag"]


async def test_a_registration_number_must_fit_the_form_the_pack_gives_for_the_body(
    client_for: ClientFor,
    expert: uuid.UUID,  # noqa: F811
    cell_region: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for pack in default_library().jurisdictions_in(cell_region):
        monkeypatch.setitem(pack.meta, "registration_number_formats", {"ZZ-REG": r"ZZ\d{4}"})
    client = await client_for(expert)
    tag = (await client.get("/v1/me/profile")).headers["etag"]
    body = {"registration_body": "ZZ-REG", "registration_number": "abc"}
    refused = await client.patch("/v1/me/profile", json=body, headers={"if-match": tag})
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["fields"] == ["registration_number"]
    assert (await client.get("/v1/me/profile")).json()["registration_number"] != "abc"

    ok = await client.patch("/v1/me/profile", json={**body, "registration_number": "ZZ1234"}, headers={"if-match": tag})
    assert ok.status_code == 200, ok.text
    # Decided 23 Dec (R4-13): a body the pack does not list is refused.
    other = await client.patch(
        "/v1/me/profile",
        json={"registration_body": "Another body", "registration_number": "abc"},
        headers={"if-match": ok.headers["etag"]},
    )
    assert other.status_code == 422, other.text
    assert other.json()["error"]["fields"] == ["registration_body"]
