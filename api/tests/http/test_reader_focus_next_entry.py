"""Slice B, focused review (decision 0048, audit row FR-06): which entry comes next is the server's to say.

`GET /v1/cases/{id}/entries/next?after=` answers `{status, entry}`: the first entry the person asking has not read,
going on from `after` (from the start without it). The order is the one the lists are sent in: the entries to be read
(an open obligation) in bundle order, then the others by level, in bundle order. It wraps round to what was passed
over; `after` itself comes last.

No entry means everything is read only when the status is `ready` or `partial`. While the sort is not ready there is
no order, and the status says so. The entry is as the lists show it, so before its page is read it says only where it
is (rule 3).
"""

# ruff: noqa: F811  (the fixtures imported from the list's tests)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import (  # noqa: F401
    BEFORE,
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
    """The pages in the order the lists send them: nothing is owed, 8 and 3 were raised by a search (an earlier level),
    the rest, one of them with no score, are on the last level."""
    for n in (6, 7, 8):
        _scored(admin, seed, world, n, "match")
    for n in (8, 3):
        _raise(admin, world, n)
    _scored(admin, seed, world, 9, None)
    return [3, 8, 1, 2, 4, 5, 6, 7, 9]


def _raise(admin: psycopg.Connection, w: dict[str, Any], n: int) -> None:
    admin.execute(
        "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
        " values (%s, %s, %s, 'rules', 'zz_secret_reason', '{w7}')",
        (w["case"], w["version"], w["entries"][n]),
    )


def _owe(admin: psycopg.Connection, w: dict[str, Any], n: int) -> None:
    """An open obligation on the page's current picture."""
    admin.execute(
        "insert into app.page_review_obligations (id, case_id, page_id, source_version_id, origin, label_key, entry_id,"
        " text_version_id) select %s, %s, s.page_id, s.id, 'core', 'period', %s, t.id from app.page_source_versions s"
        " join app.page_text_versions t on t.source_version_id = s.id"
        " where s.page_id = %s and s.superseded_at is null and t.superseded_at is null",
        (uuid.uuid4(), w["case"], w["entries"][n], w["pages"][n]),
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


async def _walk(client: Any, w: dict[str, Any], most: int) -> tuple[list[int], dict[str, Any]]:
    walked: list[int] = []
    got = await _next(client, w)
    while got["entry"] is not None:
        n = got["entry"]["first_page"]
        walked.append(n)
        assert len(walked) <= most
        await _read(client, w, n)
        got = await _next(client, w, n)
    return walked, got


async def test_going_on_from_each_entry_reads_every_one_in_the_order_of_the_lists(
    client_for: Any,
    world: dict[str, Any],
    order: list[int],
) -> None:
    client = await client_for(world["expert"])
    listed = (await client.get(f"{base(world)}/entries")).json()["entries"]
    assert [e["first_page"] for e in listed] == order
    parts = [
        (await client.get(f"{base(world)}/entries", params={"limit": 2, "cursor": at})).json() for at in range(0, 9, 2)
    ]
    assert [e["first_page"] for part in parts for e in part["entries"]] == order
    walked, got = await _walk(client, world, len(order))
    assert walked == order
    assert got == {"status": "partial", "entry": None}  # one entry has no score yet, and it was read too


async def test_going_on_reads_what_is_to_be_read_before_anything_else(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],
    order: list[int],
) -> None:
    for n in (5, 2):
        _owe(admin, world, n)
    client = await client_for(world["expert"])
    walked, _ = await _walk(client, world, len(order))
    assert walked[:2] == [2, 5]
    assert sorted(walked) == sorted(order)


async def test_from_an_entry_the_order_goes_on_then_what_was_passed_over(
    client_for: Any,
    world: dict[str, Any],
    order: list[int],
) -> None:
    client = await client_for(world["expert"])
    assert (await _next(client, world, 4))["entry"]["first_page"] == 5  # not back to the start
    await _read(client, world, 5, 6, 7, 9)
    assert (await _next(client, world, 4))["entry"]["first_page"] == 3  # passed over
    await _read(client, world, 3, 8, 1, 2)
    last = await _next(client, world, 4)
    assert last["entry"]["first_page"] == 4  # itself, not read yet: never "everything is read"
    await _read(client, world, 4)
    assert (await _next(client, world, 4))["entry"] is None


async def test_read_is_the_askers_own(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any], order: list[int]
) -> None:
    for n in (2, 5):
        _owe(admin, world, n)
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
    assert set(got["entry"]) == BEFORE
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
    assert (listed["status"], listed["counts"]) == ("ready", {"to_read": 0, "other": 5})
    assert {e["id"] for e in listed["entries"]} == {str(world["entries"][n]) for n in (1, 2, 3, 4, 5)}
