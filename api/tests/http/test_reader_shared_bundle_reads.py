"""Slice B, rule 3 with a shared bundle (ADR 0034): a page read in one case is not read in another.

Two cases of the same expert can stand on one bundle, so on the same pages. The read log is kept per case, and so is
everything said from it: the piles (`read`, `locked`, the reasons, the word ids), the must-read count, the spot check
and its answers, the page list, its `unread` filter and the progress. A read is recorded once for each case. The gate
on facts already worked this way (423 in the case where the page was not read).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.reader import repo
from tests.http.test_reader_focus_piles_routes import aconn, app, base, serve, storage, world  # noqa: F401
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def other(admin: psycopg.Connection, seed: Seed, world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """A second case of the same expert on the same bundle, sorted for itself: entry 1 raised and in its core,
    entry 5 with no link found."""
    expert = world["expert"]
    case = seed.case(seed.org(kind="personal", members={expert: "owner"}), expert, status="active")
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (world["case"], case),
    )
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (case, expert),
    )
    term = uuid.uuid4()
    version = add_focus_version(admin, case, 1, expert, {"issues": [], "terms": []})
    for n, band in ((1, "match"), (2, "none"), (3, "none"), (4, "none"), (5, "none")):
        page = str(world["pages"][n])
        matched = [{"term_id": str(term), "page_id": page, "word_ids": ["w1"]}] if n == 1 else []
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, %s, 1, %s, %s, %s)",
            (world["entries"][n], case, version, band, json.dumps(matched), n == 1, "period" if n == 1 else None),
        )
    admin.execute(
        "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
        " values (%s, %s, %s, 'rules', 'zz_secret_reason', '{w7}')",
        (case, version, world["entries"][1]),
    )
    return {**world, "case": case, "version": version}


async def read_page(client: Any, w: dict[str, Any], n: int) -> None:
    got = await client.post(f"{base(w)}/pages/{n}/read", json=read_body(w["case"], n, 9))
    assert got.status_code == 200 and got.json()["read"] is True


async def get(client: Any, w: dict[str, Any], path: str, **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/{path}", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


async def test_a_read_in_one_case_unlocks_nothing_in_the_other(
    client_for: Any,
    world: dict[str, Any],  # noqa: F811
    other: dict[str, Any],
) -> None:
    client = await client_for(world["expert"])
    await read_page(client, world, 1)
    assert (await client.get(f"{base(other)}/pages/1/facts")).status_code == 423
    for params in ({}, {"core": True}):
        listed = await get(client, other, "entries", **params)
        first = listed["entries"][0]
        assert first["id"] == str(world["entries"][1])
        assert (first["read"], first["locked"], first["raises"]) == (False, True, [])
        assert first["matched"][0]["word_ids"] == []
        assert "zz_secret_reason" not in json.dumps(listed)
    assert (listed["core_total"], listed["core_read"]) == (1, 0)
    await read_page(client, other, 1)
    listed = await get(client, other, "entries", core=True)
    assert listed["core_read"] == 1 and listed["entries"][0]["raises"][0]["word_ids"] == ["w7"]


async def test_the_spot_check_asks_for_a_read_in_its_own_case(
    client_for: Any,
    world: dict[str, Any],  # noqa: F811
    other: dict[str, Any],
) -> None:
    client = await client_for(world["expert"])
    await read_page(client, world, 5)
    drawn = (await client.post(f"{base(other)}/focus/spot-check")).json()["entries"]
    assert len(drawn) == 4 and [e["read"] for e in drawn] == [False] * 4
    answer = f"{base(other)}/focus/spot-check/answers/{world['entries'][5]}"
    refused = await client.put(answer, json={"answer": "not_relevant"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_read"
    await read_page(client, other, 5)
    assert (await client.put(answer, json={"answer": "not_relevant"})).status_code == 200


async def test_reading_an_entry_is_recorded_once_for_each_case(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    world: dict[str, Any],  # noqa: F811
    other: dict[str, Any],
) -> None:
    client = await client_for(world["expert"])
    await serve(world, world["expert"], 1)
    for w in (world, other, other):
        got = await client.post(f"{base(w)}/entries/{w['entries'][1]}/read", json={"dwell_seconds": 9})
        assert got.status_code == 200 and got.json()["read"] is True
        assert (await client.get(f"{base(w)}/pages/1/facts")).status_code == 200
    rows = admin.execute("select case_id from app.page_reads where page_id = %s", (world["pages"][1],)).fetchall()
    assert sorted(rows) == sorted([(world["case"],), (other["case"],)])


async def test_the_page_list_and_the_progress_are_about_the_case(
    client_for: Any,
    world: dict[str, Any],  # noqa: F811
    other: dict[str, Any],
) -> None:
    client = await client_for(world["expert"])
    before = await get(client, other, "progress")
    await read_page(client, world, 1)
    assert await get(client, other, "progress") == before
    listed = await get(client, other, "pages")
    assert not any(p["read"] for p in listed["pages"])
    assert len((await get(client, other, "pages", filter="unread"))["pages"]) == 5
    assert (await get(client, other, "pages/1"))["first_read_at"] is None
    assert (await get(client, world, "pages/1"))["first_read_at"] is not None
    assert len((await get(client, world, "pages", filter="unread"))["pages"]) == 4


async def test_the_progress_of_many_cases_at_once_is_about_each_case(
    client_for: Any,
    api_db: Database,
    world: dict[str, Any],  # noqa: F811
    other: dict[str, Any],
) -> None:
    await read_page(await client_for(world["expert"]), world, 1)
    async with api_db.request(scope_for(world["expert"])) as conn:
        many = await repo.progress_many(conn, [world["case"], other["case"]], world["expert"])
    assert (many[world["case"]][0], many[other["case"]][0]) == (1, 0)
