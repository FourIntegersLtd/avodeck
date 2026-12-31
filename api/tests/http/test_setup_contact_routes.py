"""Re-audit of 23 Dec 2026 (N-038, N-019): the person the report is sent to.

An address that is not an email address is refused by name; a saved person shows their email, can be
corrected (the firm too, on the day they were added) and can be removed. Removing ends the row, so the
history stays and the person drops out of `current` and of the contract other slices send from.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.instructing_parties import instructing_party_contacts
from app.core.db import Database
from tests.http.test_setup_case_routes import IP_TYPES, app, packs, url, world  # noqa: F401
from tests.support.db import ClientFor, scope_for

pytestmark = pytest.mark.anyio

PERSON = {"type_key": IP_TYPES[0], "name": "A Person", "firm": "North Firm"}


@pytest.mark.parametrize("email", ["abc", "a@b", "a b@example.test", "a@example..test", "@example.test"])
async def test_an_address_that_is_not_an_email_address_is_refused_by_name(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],  # noqa: F811
    email: str,
) -> None:
    client = await client_for(world["expert"])
    refused = await client.post(url(world, "instructing-parties"), json={**PERSON, "email": email})
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["fields"] == ["body.email"]
    assert (await client.get(url(world, "instructing-parties"))).json()["current"] == []

    made = await client.post(url(world, "instructing-parties"), json={**PERSON, "email": "a@example.test"})
    changed = await client.patch(
        url(world, f"instructing-parties/{made.json()['id']}"),
        json={"email": email},
        headers={"if-match": made.headers["etag"]},
    )
    assert changed.status_code == 422
    assert changed.json()["error"]["fields"] == ["body.email"]


async def test_an_empty_address_is_no_address_and_spaces_are_trimmed(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    blank = await client.post(url(world, "instructing-parties"), json={**PERSON, "email": "  "})
    assert blank.status_code == 201, blank.text
    assert blank.json()["email"] is None
    spaced = await client.patch(
        url(world, f"instructing-parties/{blank.json()['id']}"),
        json={"email": " o'neil+x@mail.example.test "},
        headers={"if-match": blank.headers["etag"]},
    )
    assert spaced.json()["email"] == "o'neil+x@mail.example.test"


async def test_a_listed_person_carries_the_version_to_change_them_with(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world, "instructing-parties"), json=PERSON)
    listed = (await client.get(url(world, "instructing-parties"))).json()["current"][0]
    changed = await client.patch(
        url(world, f"instructing-parties/{listed['id']}"),
        json={"email": "new@example.test"},
        headers={"if-match": f'"{listed["version"]}"'},
    )
    assert changed.status_code == 200, changed.text


async def test_a_firm_typed_wrongly_today_is_corrected_in_place(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    made = await client.post(url(world, "instructing-parties"), json=PERSON)
    fixed = await client.patch(
        url(world, f"instructing-parties/{made.json()['id']}"),
        json={"firm": "South Firm"},
        headers={"if-match": made.headers["etag"]},
    )
    assert fixed.status_code == 200, fixed.text
    assert (fixed.json()["id"], fixed.json()["firm"]) == (made.json()["id"], "South Firm")
    listed = (await client.get(url(world, "instructing-parties"))).json()
    assert [p["firm"] for p in listed["current"]] == ["South Firm"]
    assert listed["history"] == []


async def test_removing_a_person_takes_them_off_the_list_the_report_is_sent_to(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],  # noqa: F811
    api_db: Database,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    first = await client.post(url(world, "instructing-parties"), json={**PERSON, "email": "a@example.test"})
    await client.post(url(world, "instructing-parties"), json={**PERSON, "firm": "South Firm"})
    path = url(world, f"instructing-parties/{first.json()['id']}")

    viewer = await client_for(world["viewer"])
    assert (await viewer.delete(path)).status_code == 403
    assert (await (await client_for(world["outsider"])).delete(path)).status_code == 404

    client = await client_for(world["expert"])
    assert (await client.delete(path)).status_code == 204
    listed = (await client.get(url(world, "instructing-parties"))).json()
    assert [p["firm"] for p in listed["current"]] == ["South Firm"]
    assert [p["firm"] for p in listed["history"]] == ["North Firm"]
    assert listed["joint"] is False
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert [p.firm for p in await instructing_party_contacts(conn, world["case"])] == ["South Firm"]
    assert (await client.delete(path)).status_code == 409
    assert (await client.delete(url(world, f"instructing-parties/{uuid.uuid4()}"))).status_code == 404
    audited = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'case.instructing_party_removed'",
        (world["case"],),
    ).fetchone()
    assert audited is not None and audited[0] == 1
