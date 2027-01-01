"""Slice B, focused review (decision 0048): the must-read core as one list.

- `GET /entries?core=true` lists the must-read core whatever pile each entry is in, in page order and in parts
  (`cursor`, `limit`, `next_cursor`), each entry exactly as in the piles; with `pile` as well, the core of that pile.
- The answer then also carries `core_total` (how many entries the core holds) and `core_read` (how many of them the
  person asking has read): about the whole core, whatever part of it is shown. Without `core=true` it is as it was.
- The blind read holds there as everywhere (rule 3): reasons and word ids wait for the person's own read, and asking
  for the list again after the read gives them.
- Until the sort is ready nothing is listed and both counts are 0. An outsider gets 404, as does everyone with focused
  review off.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import aconn, app, base, serve, storage, world  # noqa: F401
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def cored(admin: psycopg.Connection, world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """Entries 2, 4 and 5 (three different piles) are the must-read core."""
    for n in (5, 2, 4):
        admin.execute(
            "update app.entry_focus_scores set core = true, core_reason = 'kind' where entry_id = %s",
            (world["entries"][n],),
        )
    return world


async def _get(client: Any, w: dict[str, Any], **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/entries", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


async def test_the_core_is_one_list_in_page_order_whatever_the_pile(client_for: Any, cored: dict[str, Any]) -> None:
    client = await client_for(cored["expert"])
    got = await _get(client, cored, core=True)
    assert [e["id"] for e in got["entries"]] == [str(cored["entries"][n]) for n in (2, 4, 5)]
    assert [e["band"] for e in got["entries"]] == ["possible", "unreadable", "none"]
    assert all(e["core"] and e["core_reason"] == "kind" for e in got["entries"])
    assert (got["core_total"], got["core_read"], got["next_cursor"]) == (3, 0, None)
    # the counts of the piles are still those of the whole bundle
    assert got["counts"] == (await _get(client, cored))["counts"]
    one = await _get(client, cored, core=True, pile="none")
    assert [e["id"] for e in one["entries"]] == [str(cored["entries"][5])]
    assert (one["core_total"], one["core_read"]) == (3, 0)


async def test_the_core_comes_in_parts_and_its_counts_are_about_all_of_it(
    client_for: Any,
    cored: dict[str, Any],
    serve: Any,  # noqa: F811
) -> None:
    client = await client_for(cored["expert"])
    await serve(cored, cored["expert"], 4)
    read = await client.post(f"{base(cored)}/entries/{cored['entries'][4]}/read", json={"dwell_seconds": 9})
    assert read.status_code == 200
    first = await _get(client, cored, core=True, limit=2)
    assert [e["id"] for e in first["entries"]] == [str(cored["entries"][n]) for n in (2, 4)]
    assert (first["core_total"], first["core_read"], first["next_cursor"]) == (3, 1, 2)
    rest = await _get(client, cored, core=True, limit=2, cursor=2)
    assert [e["id"] for e in rest["entries"]] == [str(cored["entries"][5])]
    assert (rest["core_total"], rest["core_read"], rest["next_cursor"]) == (3, 1, None)
    past = await _get(client, cored, core=True, cursor=50)
    assert (past["entries"], past["core_total"], past["core_read"]) == ([], 3, 1)


async def test_read_is_the_askers_own(client_for: Any, cored: dict[str, Any], serve: Any) -> None:  # noqa: F811
    await serve(cored, cored["assistant"], 2)
    assistant = await client_for(cored["assistant"])
    read = await assistant.post(f"{base(cored)}/entries/{cored['entries'][2]}/read", json={"dwell_seconds": 9})
    assert read.status_code == 200
    assert (await _get(assistant, cored, core=True))["core_read"] == 1
    assert (await _get(await client_for(cored["expert"]), cored, core=True))["core_read"] == 0


async def test_the_plain_list_is_as_it_was(client_for: Any, cored: dict[str, Any]) -> None:
    client = await client_for(cored["expert"])
    for params in ({}, {"core": False}, {"pile": "none"}):
        got = await _get(client, cored, **params)
        assert "core_total" not in got and "core_read" not in got
    assert len((await _get(client, cored))["entries"]) == 5


async def test_reasons_and_words_wait_for_the_read_then_come_with_the_next_request(
    client_for: Any,
    admin: psycopg.Connection,
    cored: dict[str, Any],
    serve: Any,  # noqa: F811
) -> None:
    admin.execute(
        "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
        " values (%s, %s, %s, 'rules', 'symptom', %s)",
        (cored["case"], cored["version"], cored["entries"][4], ["w7"]),
    )
    client = await client_for(cored["expert"])
    before = (await _get(client, cored, core=True, cursor=1, limit=1))["entries"][0]
    assert before["locked"] and before["raises"] == [] and before["routes"] == ["rules"]
    assert "w7" not in str(before) and "symptom" not in str(before)
    await serve(cored, cored["expert"], 4)
    assert (await client.post(f"{base(cored)}/pages/4/read", json=read_body(cored["case"], 4, 9))).status_code == 200
    after = (await _get(client, cored, core=True, cursor=1, limit=1))["entries"][0]
    assert after["id"] == before["id"] and not after["locked"]
    assert [(r["route"], r["reason_key"], r["word_ids"]) for r in after["raises"]] == [("rules", "symptom", ["w7"])]


async def test_nothing_is_listed_or_counted_until_the_first_sort_is_ready(
    client_for: Any, admin: psycopg.Connection, seed: Seed, cored: dict[str, Any]
) -> None:
    admin.execute("delete from app.entry_focus_scores where case_id = %s", (cored["case"],))
    job = seed.job(cored["case"], kind="score_focus")
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    got = await _get(await client_for(cored["expert"]), cored, core=True)
    assert got["status"] == "scoring"
    assert (got["entries"], got["core_total"], got["core_read"], got["next_cursor"]) == ([], 0, 0, None)


async def test_who_may_ask(client_for: Any, admin: psycopg.Connection, cored: dict[str, Any]) -> None:
    url = f"{base(cored)}/entries"
    for who, status in (("viewer", 200), ("assistant", 200), ("stranger", 404)):
        got = await (await client_for(cored[who])).get(url, params={"core": True})
        assert got.status_code == status, who
    unknown = f"/v1/cases/{uuid.uuid4()}/entries"
    expert = await client_for(cored["expert"])
    assert (await expert.get(unknown, params={"core": True})).status_code == 404
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (cored["case"],))
    assert (await expert.get(url, params={"core": True})).status_code == 404
