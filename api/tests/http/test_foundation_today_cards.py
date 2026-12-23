"""Today as one card per case (U-078, U-017): the server says which report is late, puts it first,
and names the case the person last worked in."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import psycopg
import pytest
from fastapi import FastAPI

from app.core.db import Database
from tests.support.db import ClientFor
from tests.support.files import build_app
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    return build_app(api_db, auth_env)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, uuid.UUID]:
    p = {n: seed.person() for n in ("expert", "other")}
    p["org"] = seed.org(kind="team", members={p["expert"]: "expert", p["other"]: "owner"})
    for name, status, due in (
        ("soon", "active", date.today() + timedelta(days=5)),
        ("late", "active", date.today() - timedelta(days=30)),
        ("sent", "served", date.today() - timedelta(days=30)),
    ):
        p[name] = seed.case(p["org"], p["expert"], status=status)
        admin.execute("update app.cases set due_date = %s where id = %s", (due, p[name]))
    admin.commit()
    return p


async def test_a_late_report_is_said_and_comes_first(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    body = (await (await client_for(world["expert"])).get("/v1/today")).json()
    cards = body["cases"]
    assert cards[0]["case_id"] == str(world["late"])
    assert {c["case_id"]: c["late"] for c in cards} == {
        str(world["late"]): True,
        str(world["soon"]): False,
        str(world["sent"]): False,
    }


async def test_the_case_last_worked_in_is_named(
    client_for: ClientFor, world: dict[str, uuid.UUID], admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get("/v1/today")).json()["last_case_id"] is None
    for who, case in (("expert", "late"), ("expert", "soon"), ("other", "sent")):
        admin.execute(
            "insert into app.audit_log (person_id, case_id, action, target) values (%s, %s, 'case.updated', 'case')",
            (world[who], world[case]),
        )
    admin.commit()
    assert (await client.get("/v1/today")).json()["last_case_id"] == str(world["soon"])
