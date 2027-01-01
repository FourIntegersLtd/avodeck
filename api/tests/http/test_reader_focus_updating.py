"""Slice B, focused review: the reading order while the same focus is sorted again.

A decision on a copy or on a page set aside queues a new sort of the same confirmed version. The order the last
finished sort left still stands, so the lists, the counts and "the next entry" keep serving it, and
`GET /v1/cases/{id}/entries` says so with `updating: true` (left out at any other time). An entry that sort did not
have (its page was brought back, or split since) is listed on the last level: no record drops out of the order. The
first sort of a version has no order to show yet, and what must not rest on an order about to change (the spot check)
still waits.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.features.reader import reading_order
from tests.http.test_reader_focus_piles_routes import (  # noqa: F401
    BANDS,
    BEFORE,
    _scored,
    aconn,
    app,
    base,
    storage,
    world,
)
from tests.support.focus import add_focus_version
from tests.support.page_versions import read_body
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def confirm(admin: psycopg.Connection, w: dict[str, Any], version: int) -> uuid.UUID:
    return add_focus_version(admin, w["case"], version, w["expert"], {"issues": [], "terms": []})


def sort(
    admin: psycopg.Connection,
    w: dict[str, Any],
    version: uuid.UUID,
    bands: dict[int, str],
    core: tuple[int, ...] = (),
) -> None:
    for n, band in bands.items():
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, %s, 1, '[]', %s, %s)",
            (w["entries"][n], w["case"], version, band, n in core, "period" if n in core else None),
        )


SAME = dict(zip((1, 2, 3, 4, 5), BANDS, strict=True))


def _step(admin: psycopg.Connection, job: uuid.UUID, *path: str) -> None:
    for status in path:
        admin.execute("update app.jobs set status = %s where id = %s", (status, job))


def sort_again(admin: psycopg.Connection, seed: Seed, w: dict[str, Any], *path: str) -> uuid.UUID:
    job = seed.job(w["case"], kind="score_focus")
    _step(admin, job, *path)
    return job


async def _get(client: Any, w: dict[str, Any], what: str = "entries", **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/{what}", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


@pytest.mark.parametrize(
    ("path", "ends"),
    [((), ("running", "done")), (("running",), ("done",)), (("running", "paused"), ("running", "done"))],
    ids=["queued", "running", "paused"],
)
async def test_the_last_finished_order_is_served_while_the_records_are_sorted_again(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    path: tuple[str, ...],
    ends: tuple[str, ...],
) -> None:
    client = await client_for(world["expert"])
    asked: list[dict[str, Any]] = [{}, {"list": "other"}, {"limit": 2, "cursor": 2}]
    asked.append({"entry_id": str(world["entries"][2])})
    before = [await _get(client, world, **params) for params in asked]
    first, third = await _get(client, world, "entries/next"), str(world["entries"][3])
    then = await _get(client, world, "entries/next", after=third)
    assert all(b["status"] == "ready" and b["entries"] and "updating" not in b for b in before)

    job = sort_again(admin, seed, world, *path)
    assert [await _get(client, world, **params) for params in asked] == [{**b, "updating": True} for b in before]
    assert await _get(client, world, "entries/next") == first and first["entry"] is not None
    assert await _get(client, world, "entries/next", after=third) == then

    _step(admin, job, *ends)
    assert [await _get(client, world, **params) for params in asked] == before


async def test_a_page_brought_back_and_a_page_split_since_are_listed_on_the_last_level(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    copy, piece = _scored(admin, seed, world, 6, None), _scored(admin, seed, world, 7, None)
    pages = world["pages"]
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (pages[1], pages[6]))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, 'confirmed' from app.pages where id = %s",
        (pages[6],),
    )
    sort_again(admin, seed, world)
    client = await client_for(world["expert"])
    had = {str(world["entries"][n]) for n in SAME}

    async def late() -> list[str]:
        got = await _get(client, world)
        assert (got["status"], got["updating"]) == ("partial", True)
        assert sum(got["counts"].values()) == len(got["entries"])
        assert had <= {e["id"] for e in got["entries"]}
        new = [e for e in got["entries"] if e["id"] not in had]
        assert all(set(e) == BEFORE and e["sort_order"] == 5 for e in new)
        return [e["id"] for e in new]

    assert await late() == [str(piece)]
    admin.execute("update app.page_analysis set duplicate_status = 'kept' where page_id = %s", (pages[6],))
    admin.execute("update app.pages set duplicate_of_page_id = null where id = %s", (pages[6],))
    assert await late() == [str(copy), str(piece)]
    for n in SAME:
        assert (
            await client.post(f"{base(world)}/pages/{n}/read", json=read_body(world["case"], n, 9))
        ).status_code == 200
    assert (await _get(client, world, "entries/next"))["entry"]["id"] == str(copy)  # it is still to be read


async def test_the_first_sort_of_a_new_version_shows_no_order_yet(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    confirm(admin, world, 2)
    sort_again(admin, seed, world, "running")
    client = await client_for(world["expert"])
    got = await _get(client, world)
    assert (got["status"], got["focus_version"], got["entries"]) == ("scoring", 2, []) and "updating" not in got
    assert await _get(client, world, "entries/next") == {"status": "scoring", "entry": None}


@pytest.mark.parametrize(("under_way", "after"), [(True, "sorting_again"), (False, "scoring_status")])
async def test_issues_confirmed_while_the_order_is_being_read_never_give_an_empty_order(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    under_way: bool,
    after: str,
) -> None:
    """A confirm lands between the question whether there is an order and the reading of it."""
    asked = getattr(reading_order, after)
    done: list[uuid.UUID] = []

    async def then_confirmed(*args: Any) -> Any:
        answer = await asked(*args)
        if not done:
            done.append(confirm(admin, world, 2))
            sort_again(admin, seed, world)
        return answer

    if under_way:
        sort_again(admin, seed, world)
    client = await client_for(world["expert"])
    monkeypatch.setattr(reading_order, after, then_confirmed)
    got = await _get(client, world)
    assert done and (got["status"], got["focus_version"], got["entries"]) == ("scoring", 2, [])
    assert "updating" not in got


def _between(monkeypatch: pytest.MonkeyPatch, name: str, call: int, happens: Any) -> None:
    """`happens` just after the `call`th time the order is worked out through the contract function `name`."""
    asked, calls = getattr(reading_order, name), 0

    async def then(*args: Any) -> Any:
        nonlocal calls
        answer = await asked(*args)
        calls += 1
        if calls == call:
            happens()
        return answer

    monkeypatch.setattr(reading_order, name, then)


@pytest.mark.parametrize("what", ["entries", "entries/next"])
async def test_a_first_sort_that_ends_while_the_order_is_being_read_gives_the_order(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    """Never `ready` with nothing in it: the screen would say that every entry was read."""
    second = confirm(admin, world, 2)
    job = sort_again(admin, seed, world, "running")

    def ends() -> None:
        sort(admin, world, second, SAME)
        _step(admin, job, "done")

    client = await client_for(world["expert"])
    _between(monkeypatch, "entry_bands", 1, ends)
    got = await _get(client, world, what)
    assert got["status"] == "ready"
    first = got["entry"] if what == "entries/next" else got["entries"][0]
    assert first["id"] == str(world["entries"][1])
    if what == "entries":
        assert (got["focus_version"], got["counts"], len(got["entries"])) == (
            2,
            {"to_read": 0, "other": 5},
            5,
        )


@pytest.mark.parametrize("what", ["entries", "entries/next"])
async def test_issues_confirmed_again_just_as_the_first_sort_ends_give_the_wait(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    second = confirm(admin, world, 2)
    job = sort_again(admin, seed, world, "running")

    def ends() -> None:
        sort(admin, world, second, SAME)
        _step(admin, job, "done")

    def confirmed_again() -> None:
        confirm(admin, world, 3)
        sort_again(admin, seed, world)

    client = await client_for(world["expert"])
    _between(monkeypatch, "entry_bands", 1, ends)
    _between(monkeypatch, "scoring_status", 2, confirmed_again)
    got = await _get(client, world, what)
    assert got["status"] == "scoring" and not got.get("entries") and not got.get("entry")


async def test_an_order_whose_every_page_was_set_aside_is_ready_and_empty(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """There is nothing left to read, and no sort to wait for."""
    admin.execute(
        "update app.pages set superseded_by_page_id = %s where id = any(%s)",
        (world["pages"][1], [p for n, p in world["pages"].items() if n != 1]),
    )
    admin.execute("delete from app.entry_focus_scores where entry_id = %s", (world["entries"][1],))
    admin.execute("delete from app.record_entries where id = %s", (world["entries"][1],))
    got = await _get(await client_for(world["expert"]), world)
    assert (got["status"], got["entries"]) == ("ready", [])


async def test_a_new_sort_that_failed_is_said_and_not_called_an_update(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    sort_again(admin, seed, world, "running", "failed")
    got = await _get(await client_for(world["expert"]), world)
    assert (got["status"], got["entries"]) == ("failed", []) and "updating" not in got


async def test_what_must_not_rest_on_an_order_about_to_change_still_waits(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    sort(admin, world, confirm(admin, world, 2), {**SAME, 1: "none"})
    client = await client_for(world["expert"])
    job = sort_again(admin, seed, world)
    refused = await client.post(f"{base(world)}/focus/spot-check")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_ready"
    _step(admin, job, "running", "done")
    assert (await client.post(f"{base(world)}/focus/spot-check")).status_code == 200


async def test_the_reasons_still_wait_for_the_read(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    world: dict[str, Any],  # noqa: F811
) -> None:
    sort_again(admin, seed, world)
    client = await client_for(world["expert"])
    entry = (await _get(client, world))["entries"][0]
    assert set(entry) == BEFORE
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 423
