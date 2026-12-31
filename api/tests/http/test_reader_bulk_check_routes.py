"""Slice B, screen S09: "These are all right" for one set of results (decision 0041).

`POST /v1/cases/{id}/pages/{n}/facts/check` `{facts: [{id, version}]}`: the named expert (`bulk_check`), only
after the page is read (423 `blind_read`). Every fact must be a suggestion of that page, of one results kind
and one date, each at the version sent; otherwise nothing at all changes. Each fact passes rule 2 and gets its
own check-log row and audit row.
"""

# ruff: noqa: F811 (the fixtures of the checking tests are imported and then named as arguments)

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import httpx
import psycopg
import pytest

from tests.http.test_reader_verify_routes import CRYPTO, aconn, act, app, base, facts, log, read, world  # noqa: F401
from tests.support.contracts import add_question
from tests.support.facts_seed import insert_fact

pytestmark = pytest.mark.anyio


@pytest.fixture
def results(admin: psycopg.Connection, world: dict[str, Any]) -> list[uuid.UUID]:
    """Two results on page 118, each citing words already there."""
    words, value = admin.execute(
        "select word_ids, value from app.facts where page_id = %s order by created_at, id limit 1", (world["page_id"],)
    ).fetchone()  # type: ignore[misc]
    return [_result(admin, world, value, words) for _ in range(2)]


def _result(
    admin: psycopg.Connection,
    w: dict[str, Any],
    value: str,
    words: list[str],
    *,
    kind: str = "result",
    on: date | None = date(2024, 5, 15),
) -> uuid.UUID:
    return insert_fact(admin, w["case"], w["page_id"], kind, {}, value, words, on, "suggested")


def _cited(admin: psycopg.Connection, fact_id: uuid.UUID) -> tuple[str, list[str]]:
    row = admin.execute("select value, word_ids from app.facts where id = %s", (fact_id,)).fetchone()
    assert row is not None
    return row


def _rows(admin: psycopg.Connection, ids: list[uuid.UUID]) -> list[tuple[uuid.UUID, int]]:
    return [(i, admin.execute("select version from app.facts where id = %s", (i,)).fetchone()[0]) for i in ids]  # type: ignore[index]


def _statuses(admin: psycopg.Connection, ids: list[uuid.UUID]) -> list[str]:
    return [admin.execute("select status from app.facts where id = %s", (i,)).fetchone()[0] for i in ids]  # type: ignore[index]


async def check(
    client: httpx.AsyncClient, w: dict[str, Any], pairs: list[tuple[Any, int]], n: int = 118
) -> httpx.Response:
    body = {"facts": [{"id": str(i), "version": v} for i, v in pairs]}
    return await client.post(f"{base(w)}/pages/{n}/facts/check", json=body)


async def test_a_set_of_results_is_checked_fact_by_fact(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    client = world["client"]
    await read(client, world)

    response = await check(client, world, _rows(admin, results))
    assert response.status_code == 200, response.text
    out = response.json()["facts"]
    assert [f["id"] for f in out] == [str(i) for i in results]
    assert all(f["status"] == "verified" and f["verified_by"] == str(world["expert"]) for f in out)
    for fact_id in results:
        assert [r[0] for r in log(admin, str(fact_id))] == ["correct"]
        audited = admin.execute(
            "select count(*) from app.audit_log where action = 'fact.bulk_checked' and target = %s",
            (f"fact:{fact_id}",),
        ).fetchone()
        assert audited == (1,)


async def test_nothing_is_checked_before_the_page_is_read(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    response = await check(world["client"], world, _rows(admin, results))
    assert response.status_code == 423 and response.json()["error"]["code"] == "blind_read"
    assert _statuses(admin, results) == ["suggested", "suggested"]


async def _refused(
    admin: psycopg.Connection, w: dict[str, Any], pairs: list[tuple[Any, int]], status: int, keep: list[uuid.UUID]
) -> None:
    before = _statuses(admin, keep)
    logged = [log(admin, str(i)) for i in keep]
    response = await check(w["client"], w, pairs)
    assert response.status_code == status, response.text
    assert _statuses(admin, keep) == before
    assert [log(admin, str(i)) for i in keep] == logged


async def test_one_wrong_id_refuses_the_whole_request(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    await read(world["client"], world)
    value, words = _cited(admin, results[0])
    first = _rows(admin, results[:1])
    # An id that is no fact of this page.
    await _refused(admin, world, [*first, (uuid.uuid4(), 1)], 404, results)
    # A version that moved on.
    await _refused(admin, world, [*first, (results[1], 9)], 412, results)
    # Not a results kind, and a result of another date.
    other_kind = _result(admin, world, value, words, kind="consultation")
    await _refused(admin, world, [*first, *_rows(admin, [other_kind])], 409, results)
    other_day = _result(admin, world, value, words, on=date(2023, 1, 1))
    await _refused(admin, world, [*first, *_rows(admin, [other_day])], 409, results)
    # The cited words do not show the value (rule 2).
    wrong = _result(admin, world, "not on this page", words)
    await _refused(admin, world, [*first, *_rows(admin, [wrong])], 422, results)


async def test_a_fact_already_checked_is_not_in_the_set(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    client = world["client"]
    await read(client, world)
    done = next(f for f in await facts(client, world) if f["id"] == str(results[1]))
    assert (await act(client, world, done, action="correct")).status_code == 200
    response = await check(client, world, _rows(admin, results))
    assert response.status_code == 409
    assert _statuses(admin, results) == ["suggested", "verified"]


async def test_a_suggestion_marked_to_check_is_never_in_a_set(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    """The reading job doubted it (BLOCKS-003): it is checked by itself, and that takes the mark away."""
    client = world["client"]
    await read(client, world)
    admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, at)"
        " select case_id, id, 'recheck', created_at from app.facts where id = %s",  # stored with the fact
        (results[1],),
    )
    await _refused(admin, world, _rows(admin, results), 409, results)
    marked = next(f for f in await facts(client, world) if f["id"] == str(results[1]))
    assert marked["needs_recheck"] is True
    done = await act(client, world, marked, action="correct")
    assert done.status_code == 200 and done.json()["needs_recheck"] is False
    undone = await act(client, world, done.json(), "undo")
    assert undone.status_code == 200 and undone.json()["needs_recheck"] is True, "undo brings the mark back"
    await _refused(admin, world, _rows(admin, results), 409, results)
    wrong = await act(client, world, undone.json(), action="not_right")
    assert wrong.status_code == 200, wrong.text
    back = await act(client, world, wrong.json(), "undo")
    assert back.status_code == 200 and back.json()["status"] == "suggested"
    assert back.json()["needs_recheck"] is True, "and so does undoing 'not right'"
    await _refused(admin, world, _rows(admin, results), 409, results)


async def test_only_the_named_expert_checks_a_set(
    admin: psycopg.Connection, client_for: Any, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    await read(world["client"], world)
    assistant = await client_for(world["assistant"])
    assert (await check(assistant, world, _rows(admin, results))).status_code == 403


async def test_checking_a_set_queues_link_suggestions(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    add_question(admin, world["case"], status="confirmed")
    await read(world["client"], world)

    assert (await check(world["client"], world, _rows(admin, results))).status_code == 200
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'suggest_links'", (world["case"],)
    ).fetchone()
    assert row == (1,)


async def test_a_date_to_check_is_not_among_the_results_that_are_all_right(
    admin: psycopg.Connection, world: dict[str, Any], results: list[uuid.UUID]
) -> None:
    await read(world["client"], world)
    value, words = _cited(admin, results[0])
    unsure = insert_fact(
        admin, world["case"], world["page_id"], "result", {}, value, words, date(2024, 5, 15), "suggested",
        date_basis="please_check",
    )  # fmt: skip
    await _refused(admin, world, _rows(admin, [*results, unsure]), 409, [*results, unsure])
