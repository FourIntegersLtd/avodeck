"""Slice B, focused review (decision 0048, audit row FR-06): which entry comes next is the server's to say.

`GET /v1/cases/{id}/entries/next?after=` answers `{status, entry}`: the first entry the person asking has not read,
going on from `after` (from the start without it). The order is the one the lists are sent in: the must-read core in
page order, then each group in turn and, in a group, the core, then those a search raised, then the rest. From an entry
it is the rest of its own list, then the other lists, then what was passed over in its own; the entry itself comes last.

No entry means everything is read only when the status is `ready` or `partial`. While the sort is not ready there is
no order, and the status says so. The entry is as the lists show it, so its reasons and word ids wait for the read
(rule 3).
"""

# ruff: noqa: F811  (the fixtures imported from the list's tests)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import (  # noqa: F401
    GROUPS,
    _scored,
    aconn,
    app,
    base,
    serve,
    storage,
    world,
)
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
def order(admin: psycopg.Connection, seed: Seed, world: dict[str, Any]) -> list[int]:
    """The pages in the order they are to be read: 2 and 5 are the core, 8 was raised by a search, 7 scores highest."""
    for n, score in ((6, 1.0), (7, 5.0), (8, 0.5)):
        _scored(admin, seed, world, n, "match", score)
    for n in (5, 2):
        admin.execute(
            "update app.entry_focus_scores set core = true, core_reason = 'kind' where entry_id = %s",
            (world["entries"][n],),
        )
    _raise(admin, world, 8)
    _scored(admin, seed, world, 9, None)
    return [2, 5, 8, 7, 1, 6, 3, 4, 9]


def _raise(admin: psycopg.Connection, w: dict[str, Any], n: int) -> None:
    admin.execute(
        "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
        " values (%s, %s, %s, 'rules', 'zz_secret_reason', '{w7}')",
        (w["case"], w["version"], w["entries"][n]),
    )


async def _next(client: Any, w: dict[str, Any], after: int | None = None) -> dict[str, Any]:
    params = {} if after is None else {"after": str(w["entries"][after])}
    got = await client.get(f"{base(w)}/entries/next", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    assert set(body) == {"status", "entry"}
    return body


async def _read(client: Any, w: dict[str, Any], *pages: int) -> None:
    for n in pages:
        assert (await client.post(f"{base(w)}/pages/{n}/read", json=read_body(w["case"], n, 9))).status_code == 200


async def test_going_on_from_each_entry_reads_every_one_in_the_order_of_the_lists(
    client_for: Any,
    world: dict[str, Any],
    order: list[int],
) -> None:
    client = await client_for(world["expert"])
    walked: list[int] = []
    got = await _next(client, world)
    while got["entry"] is not None:
        n = got["entry"]["first_page"]
        walked.append(n)
        assert len(walked) <= len(order)
        await _read(client, world, n)
        got = await _next(client, world, n)
    assert walked == order
    assert got == {"status": "partial", "entry": None}  # one entry has no score yet, and it was read too
    shown: list[int] = []
    queries: list[dict[str, bool | str]] = [{"core": True}]
    queries += [{"pile": g} for g in GROUPS]
    for params in queries:
        listed = (await client.get(f"{base(world)}/entries", params=params)).json()["entries"]
        shown += [e["first_page"] for e in listed if "core" in params or not e["core"]]
    assert shown == order


async def test_a_group_is_sent_core_first_then_raised_then_the_rest_also_across_its_parts(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],
    order: list[int],
) -> None:
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'kind' where entry_id = %s",
        (world["entries"][6],),
    )
    client = await client_for(world["expert"])
    parts = [
        (await client.get(f"{base(world)}/entries", params={"pile": "match", "limit": 1, "cursor": at})).json()
        for at in range(4)
    ]
    assert [p["entries"][0]["first_page"] for p in parts] == [6, 8, 7, 1]


async def test_from_an_entry_its_own_list_goes_on_then_the_others_then_what_was_passed_over(
    client_for: Any,
    world: dict[str, Any],
    order: list[int],
) -> None:
    client = await client_for(world["expert"])
    assert (await _next(client, world, 7))["entry"]["first_page"] == 1  # not back to the core, nor to page 8
    await _read(client, world, 1, 6)
    assert (await _next(client, world, 7))["entry"]["first_page"] == 2  # the core is the first of the other lists
    await _read(client, world, 2, 5, 3, 4, 9)
    assert (await _next(client, world, 7))["entry"]["first_page"] == 8  # passed over in its own list
    await _read(client, world, 8)
    last = await _next(client, world, 7)
    assert last["entry"]["first_page"] == 7  # itself, not read yet: never "everything is read"
    await _read(client, world, 7)
    assert (await _next(client, world, 7))["entry"] is None


async def test_read_is_the_askers_own(client_for: Any, world: dict[str, Any], order: list[int]) -> None:
    assistant, expert = await client_for(world["assistant"]), await client_for(world["expert"])
    await _read(assistant, world, 2)
    assert (await _next(assistant, world))["entry"]["first_page"] == 5
    assert (await _next(expert, world))["entry"]["first_page"] == 2


async def test_the_entry_is_as_the_lists_show_it_and_its_reasons_wait_for_the_read(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],
) -> None:
    _raise(admin, world, 1)
    client = await client_for(world["expert"])
    got = await _next(client, world)
    listed = await client.get(f"{base(world)}/entries", params={"entry_id": str(world["entries"][1])})
    assert got == {"status": "ready", "entry": listed.json()["entries"][0]}
    assert got["entry"]["locked"] is True and got["entry"]["routes"] == ["rules"]
    assert "w1" not in str(got) and "w7" not in str(got) and "zz_secret_reason" not in str(got)
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 423  # asking is not reading


@pytest.mark.parametrize(("steps", "status"), [(["running"], "scoring"), (["running", "failed"], "failed")])
async def test_with_no_order_ready_it_says_so_and_names_no_entry(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],
    steps: list[str],
    status: str,
) -> None:
    admin.execute("delete from app.entry_focus_scores where case_id = %s", (world["case"],))  # a first sort
    made = seed.job(world["case"], kind="score_focus")
    for step in steps:
        admin.execute("update app.jobs set status = %s where id = %s", (step, made))
    client = await client_for(world["expert"])
    assert await _next(client, world) == {"status": status, "entry": None}
    assert await _next(client, world, 1) == {"status": status, "entry": None}


async def test_an_entry_that_is_gone_or_of_another_case_starts_from_the_beginning(
    client_for: Any,
    world: dict[str, Any],
) -> None:
    client = await client_for(world["expert"])
    got = await client.get(f"{base(world)}/entries/next", params={"after": str(uuid.uuid4())})
    assert got.status_code == 200 and got.json()["entry"]["first_page"] == 1
    assert (await client.get(f"{base(world)}/entries/next", params={"after": "nonsense"})).status_code == 422


async def test_who_may_ask(client_for: Any, admin: psycopg.Connection, world: dict[str, Any]) -> None:
    url = f"{base(world)}/entries/next"
    for who, status in (("expert", 200), ("viewer", 200), ("assistant", 200), ("stranger", 404)):
        assert (await (await client_for(world[who])).get(url)).status_code == status, who
    expert = await client_for(world["expert"])
    assert (await expert.get(f"/v1/cases/{uuid.uuid4()}/entries/next")).status_code == 404
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    assert (await expert.get(url)).status_code == 404


async def test_an_entry_with_no_score_on_a_page_set_aside_is_not_to_be_read(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    _scored(admin, seed, world, 6, None)
    _scored(admin, seed, world, 7, None)
    pages = world["pages"]
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (pages[1], pages[6]))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, 'confirmed' from app.pages where id = %s",
        (pages[6],),
    )
    admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (pages[2], pages[7]))
    client = await client_for(world["expert"])
    assert (await _next(client, world))["status"] == "ready"
    listed = (await client.get(f"{base(world)}/entries")).json()
    assert (listed["status"], listed["counts"]["unsorted"], len(listed["entries"])) == ("ready", 0, 5)
