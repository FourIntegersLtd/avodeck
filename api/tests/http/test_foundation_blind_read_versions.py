"""Rule 3 through the routes (ninth review 7.4 (p)): the facts of a page answer 423 until its current picture is read,
and again after a new one, as does every route that checks a fact. Made-up ids."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.support.db import ClientFor
from tests.support.review_rows import new_page_version, new_words
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_facts_are_shut_until_the_current_picture_is_read(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    client = await client_for(expert)
    url = f"/v1/cases/{case}/pages/1"

    async def status() -> int:
        return (await client.get(f"{url}/facts")).status_code

    async def read(version: uuid.UUID) -> Any:
        admin.execute(
            "insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id)"
            " values (%s, %s, %s, %s) on conflict do nothing",
            (page, case, expert, version),
        )
        got = await client.post(f"{url}/read", json={"dwell_seconds": 5, "source_version_id": str(version)})
        assert got.status_code == 200, got.text
        return got.json()

    first = new_page_version(admin, case, page)
    assert await status() == 423
    await read(first)
    assert await status() == 200
    new_words(admin, case, page)
    assert await status() == 200, "new words on the same picture"
    second = new_page_version(admin, case, page)
    assert await status() == 423
    check = await client.post(f"{url}/facts/check", json={"facts": [{"id": str(uuid.uuid4()), "version": 1}]})
    assert check.status_code == 423, check.text
    await read(second)
    assert await status() == 200
