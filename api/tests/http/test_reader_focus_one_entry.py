"""Slice B, focused review: one entry asked for by its id.

`GET /v1/cases/{id}/entries?entry_id=` answers with that entry alone, exactly as the lists show it, wherever it now
stands: its place can change (a new sort), its id does not. An id that is not an entry of this case, or not in the list
asked for, gives no entries; the counts stay those of the whole bundle. The access rules and
the blind read are those of the list (rule 3): before this person's read its reasons and word ids are not sent.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import (  # noqa: F401
    AFTER,
    BEFORE,
    aconn,
    app,
    base,
    storage,
    world,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def ask(client: Any, w: dict[str, Any], entry: uuid.UUID, **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/entries", params={"entry_id": str(entry), **params})
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


async def test_the_entry_is_the_one_in_its_list(client_for: Any, world: dict[str, Any]) -> None:  # noqa: F811
    client = await client_for(world["expert"])
    whole = (await client.get(f"{base(world)}/entries")).json()
    assert len(whole["entries"]) == 5
    for n, listed in enumerate(whole["entries"], start=1):
        got = await ask(client, world, world["entries"][n])
        assert got["entries"] == [listed] and got["next_cursor"] is None
        assert set(got["entries"][0]) == BEFORE
        assert got["counts"] == whole["counts"]
        assert (await ask(client, world, world["entries"][n], list="to_read"))["entries"] == []


async def test_an_entry_not_sorted_yet_is_found_too(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    late = add_entry(admin, world["case"], world["pages"][3], 2, kind="note")
    got = await ask(await client_for(world["expert"]), world, late)
    assert [(e["id"], e["list"], e["sort_order"]) for e in got["entries"]] == [(str(late), "other", 5)]
    assert set(got["entries"][0]) == BEFORE


async def test_its_reasons_wait_for_the_read(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    admin.execute(
        "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
        " values (%s, %s, %s, 'rules', 'zz_secret_reason', '{w7}')",
        (world["case"], world["version"], world["entries"][1]),
    )
    client = await client_for(world["expert"])
    before = await ask(client, world, world["entries"][1])
    assert set(before["entries"][0]) == BEFORE
    assert "w7" not in str(before) and "zz_secret_reason" not in str(before)
    assert (await client.post(f"{base(world)}/pages/1/read", json=read_body(world["case"], 1, 9))).status_code == 200
    after = (await ask(client, world, world["entries"][1]))["entries"][0]
    assert set(after) == AFTER and after["raises"][0]["word_ids"] == ["w7"]


async def test_an_id_that_is_not_an_entry_of_the_case_gives_nothing(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    elsewhere = seed.case(seed.org(kind="personal", members={world["expert"]: "owner"}), world["expert"])
    theirs = add_entry(admin, elsewhere, seed.page(elsewhere, seed.document(elsewhere), 1), 1, kind="note")
    client = await client_for(world["expert"])
    for entry in (uuid.uuid4(), theirs):
        assert (await ask(client, world, entry))["entries"] == []
    assert (await client.get(f"{base(world)}/entries", params={"entry_id": "w1"})).status_code == 422


async def test_who_may_ask(client_for: Any, admin: psycopg.Connection, world: dict[str, Any]) -> None:  # noqa: F811
    params = {"entry_id": str(world["entries"][1])}
    for who, status in (("viewer", 200), ("stranger", 404)):
        got = await (await client_for(world[who])).get(f"{base(world)}/entries", params=params)
        assert got.status_code == status, who
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    expert = await client_for(world["expert"])
    assert (await expert.get(f"{base(world)}/entries", params=params)).status_code == 404
