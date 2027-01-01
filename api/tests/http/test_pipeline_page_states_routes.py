"""`GET /v1/cases/{id}/page-states` and `GET /v1/cases/{id}/pages/{n}/regions` (ADR 0050 sections 2 and 4)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.db import ClientFor
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, uuid.UUID]:
    w = {n: seed.person() for n in ("expert", "viewer", "outsider")}
    org = seed.org(kind="team", members={w["expert"]: "owner"})
    seed.org(kind="personal", members={w["outsider"]: "owner"})
    w["case"] = seed.case(org, w["expert"], members={w["viewer"]: "viewer"})
    doc = seed.document(w["case"])
    w["one"] = seed.page(w["case"], doc, 1)
    w["two"] = seed.page(w["case"], doc, 2)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', 'x'::bytea, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
        " from app.pages where id = %s",
        (w["one"],),
    )
    admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'not_asked')", (w["one"],)
    )
    admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason, superseded_at) values (%s, '{w1}', 'struck', now())",
        (w["one"],),
    )
    admin.execute("update app.pages set state = 'failed', state_reason = 'ocr_failed' where id = %s", (w["two"],))
    return w


async def test_page_states_lists_each_page_and_counts(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(world["viewer"])
    response = await client.get(f"/v1/cases/{world['case']}/page-states")
    assert response.status_code == 200
    assert response.json() == {
        "revision": 0,
        "counts": {"cut": 1, "words_available": 0, "extracted": 0, "checked": 0, "failed": 1},
        "pages": [{"page_no": 1, "state": "cut"}, {"page_no": 2, "state": "failed"}],
    }


async def test_the_failure_reason_is_not_in_the_response(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(world["expert"])
    response = await client.get(f"/v1/cases/{world['case']}/page-states")
    assert response.status_code == 200
    assert "ocr_failed" not in response.text and "reason" not in response.text


async def test_regions_are_locked_until_the_page_is_read(
    client_for: ClientFor, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    client = await client_for(world["expert"])
    url = f"/v1/cases/{world['case']}/pages/1/regions"
    locked = await client.get(url)
    assert locked.status_code == 423 and locked.json()["error"]["code"] == "blind_read"
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
        " values (%s, %s, %s, 5, %s)",
        (world["case"], world["one"], world["expert"], version_page(admin, world["case"], world["one"])),
    )
    response = await client.get(url)
    assert response.status_code == 200
    [region] = response.json()["regions"]
    assert (region["word_ids"], region["reason"]) == (["w1"], "not_asked")
    missing = await client.get(f"/v1/cases/{world['case']}/pages/9/regions")
    assert missing.status_code == 423  # unread, like the facts route: no hint which pages exist


async def test_someone_outside_the_case_gets_404(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(world["outsider"])
    for path in ("page-states", "pages/1/regions"):
        response = await client.get(f"/v1/cases/{world['case']}/{path}")
        assert response.status_code == 404, path
