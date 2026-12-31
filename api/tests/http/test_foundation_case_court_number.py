"""The court or claim number on GET and PATCH /v1/cases/{case_id} (N-039): trimmed, blank clears it, and only
a role that may edit the case's setup changes it (rule 9)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def team(seed: Seed) -> dict[str, uuid.UUID]:
    p = {n: seed.person() for n in ("expert", "viewer", "outsider")}
    org = seed.org(kind="team", members={p["expert"]: "owner", p["viewer"]: "viewer"})
    seed.org(kind="personal", members={p["outsider"]: "owner"})
    p["case"] = seed.case(org, p["expert"], members={p["viewer"]: "viewer"})
    return p


async def test_the_number_is_saved_trimmed_read_back_and_cleared_by_a_blank(
    client_for: ClientFor, team: dict[str, uuid.UUID]
) -> None:
    client = await client_for(team["expert"])
    url = f"/v1/cases/{team['case']}"
    assert (await client.get(url)).json()["court_number"] is None
    saved = await client.patch(url, json={"court_number": "  ZZ-12/7  "}, headers={"if-match": '"1"'})
    assert saved.status_code == 200, saved.text
    assert (await client.get(url)).json()["court_number"] == "ZZ-12/7"
    cleared = await client.patch(url, json={"court_number": "   "}, headers={"if-match": saved.headers["etag"]})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["court_number"] is None


@pytest.mark.parametrize(("who", "status"), [("viewer", 403), ("outsider", 404)])
async def test_the_number_is_not_changed_by_a_refused_role(
    who: str, status: int, client_for: ClientFor, team: dict[str, uuid.UUID], admin: psycopg.Connection
) -> None:
    resp = await (await client_for(team[who])).patch(
        f"/v1/cases/{team['case']}", json={"court_number": "ZZ-1"}, headers={"if-match": '"1"'}
    )
    assert resp.status_code == status, resp.text
    row = admin.execute("select court_number, version from app.cases where id = %s", (team["case"],)).fetchone()
    assert row == (None, 1)
