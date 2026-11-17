"""Screen 06b: the confirmed focus version says who put each word there (decision 0039).

The report states when a search word was suggested by the model, so `POST /focus/confirm` writes each word's
`origin` (as stored on `focus_terms.origin`: `pack`, `ai` or `expert`) into the version's snapshot and the contract
`accepted_terms` reads it back. A version confirmed before the snapshot carried origins has none; that alone is not
a change the expert has to confirm, and an unchanged confirm does not make a new version.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import accepted_terms
from tests.http.test_setup_focus_confirm import arrange, focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for

pytestmark = pytest.mark.anyio


async def test_confirming_writes_each_words_origin_and_the_contract_reads_it(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is True
    snap = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snap is not None
    assert {t["term"]: t["origin"] for t in snap[0]["terms"]} == {
        "fever": "pack",
        "bowel symptoms": "ai",
        "review letter": "expert",
    }
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await accepted_terms(conn, world["case"])
    assert {t.term: t.origin for t in found} == {"fever": "pack", "bowel symptoms": "ai", "review letter": "expert"}


async def test_a_version_confirmed_before_origins_were_written_is_not_a_change(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    # make version 1 look like one written before: the same words, no origin on any of them
    admin.execute("set session_replication_role = replica")  # the version is append-only; only the test rewrites it
    row = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert row is not None
    old = row[0]
    for term in old["terms"]:
        del term["origin"]
    admin.execute("update app.focus_versions set snapshot = %s where case_id = %s", (json.dumps(old), world["case"]))
    admin.execute("set session_replication_role = origin")

    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["version"], shown["pending_changes"]) == (1, False)
    again = (await client.post(url(world, "focus/confirm"))).json()
    assert (again["version"], again["changed"]) == (1, False)
    stored = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert stored is not None and all("origin" not in term for term in stored[0]["terms"])  # still the old shape

    # a real change is still a change, and the version it makes carries the origins
    issue = admin.execute(
        "select id from app.focus_issues where case_id = %s and origin = 'expert'", (world["case"],)
    ).fetchone()
    assert issue is not None
    added = await client.post(url(world, f"focus/issues/{issue[0]}/terms"), json={"term": "audit trail"})
    assert added.status_code == 201
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is True
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 2
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await accepted_terms(conn, world["case"])
    assert {t.term: t.origin for t in found}["audit trail"] == "expert"
    assert all(t.origin is not None for t in found)
