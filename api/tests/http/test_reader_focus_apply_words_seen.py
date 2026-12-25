"""Slice B, focused review, audit row R10-13: using the words of a spot check also confirms the issues as they stand.

- The screen sends what it showed as `seen` (the `fingerprint` of `GET /focus`, as setup's own confirm takes it) and
  the route hands it to setup with the words, so setup can refuse what the expert was not shown.
- When setup says it has changed (409 `focus_changed`) nothing is applied: the words go on waiting, and the same check
  can be tried again. A `seen` that is not a fingerprint is refused before setup is asked.
- With no body, or none of `seen`, it is refused (422): an old tab may not confirm what it never showed. (It was let
  through at first; the rule was changed on review.)
- The last two tests stand in for nothing: setup's own `GET /focus`, its fingerprint and its `add_focus_words`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.errors import ApiError
from app.features.reader import focus_words
from tests.http.test_reader_focus_spot_check_hundred import answer_all, big, shrink_to, url  # noqa: F401
from tests.http.test_reader_focus_spot_check_routes import app, read_pages, world  # noqa: F401
from tests.http.test_setup_focus_confirm import give_period
from tests.support.focus import add_focus_issue

pytestmark = pytest.mark.anyio

NOW, OLD = "a" * 64, "b" * 64


@pytest.fixture
def given() -> Iterator[list[dict[str, Any]]]:
    """A stand-in for setup, whose issues have the fingerprint `NOW`: what each call sent besides the case."""
    calls: list[dict[str, Any]] = []

    async def add(
        conn: psycopg.AsyncConnection, case_id: uuid.UUID, person: uuid.UUID, terms: tuple[str, ...], *, seen: str
    ) -> int:
        calls.append({"terms": terms, "seen": seen})
        if seen != NOW:
            raise ApiError("focus_changed", "Your issues have changed.", 409)
        return 2

    with focus_words.add_focus_word_entry.override(add):
        yield calls


async def _finished(client: Any, admin: psycopg.Connection, w: dict[str, Any]) -> None:
    shrink_to(admin, w, 1)
    drawn = [e["id"] for e in (await client.post(url(w))).json()["entries"]]
    assert (await client.post(url(w, "/add-word"), json={"term": "ferritin"})).status_code == 200
    await answer_all(client, admin, w, drawn)


async def test_what_the_expert_was_shown_goes_to_setup_with_the_words(
    client_for: Any,
    admin: psycopg.Connection,
    given: list[dict[str, Any]],
    big: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(big["expert"])
    await _finished(client, admin, big)
    done = await client.post(url(big, "/apply-words"), json={"seen": NOW})
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}
    assert given == [{"terms": ("ferritin",), "seen": NOW}]


async def test_when_the_issues_changed_since_nothing_is_applied_and_the_words_wait(
    client_for: Any,
    admin: psycopg.Connection,
    given: list[dict[str, Any]],
    big: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(big["expert"])
    await _finished(client, admin, big)
    refused = await client.post(url(big, "/apply-words"), json={"seen": OLD})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    assert (await client.get(url(big))).json()["waiting_words"] == ["ferritin"]
    assert (await client.post(url(big, "/apply-words"), json={"seen": NOW})).status_code == 200


@pytest.mark.parametrize(
    "body", [None, {}, {"seen": None}, {"seen": "not a fingerprint"}, {"seen": NOW, "terms": ["pallor"]}]
)
async def test_anything_else_is_refused_before_setup_is_asked(
    client_for: Any,
    admin: psycopg.Connection,
    given: list[dict[str, Any]],
    big: dict[str, Any],  # noqa: F811
    body: dict[str, Any] | None,
) -> None:
    client = await client_for(big["expert"])
    await _finished(client, admin, big)
    assert (await client.post(url(big, "/apply-words"), json=body)).status_code == 422
    assert given == []
    assert (await client.get(url(big))).json()["waiting_words"] == ["ferritin"]


async def _wired(client: Any, admin: psycopg.Connection, w: dict[str, Any]) -> str:
    """A finished check with a word waiting, setup's own code behind it; the fingerprint of the issues now shown."""
    add_focus_issue(admin, w["case"])
    give_period(admin, w)
    drawn = [e["id"] for e in (await client.post(url(w))).json()["entries"]]
    assert (await client.post(url(w, "/add-word"), json={"term": "ferritin"})).status_code == 200
    read_pages(admin, w, w["expert"], drawn)
    for entry in drawn:
        await client.put(url(w, f"/answers/{entry}"), json={"answer": "relevant"})
    return await _shown(client, w)


async def _shown(client: Any, w: dict[str, Any]) -> str:
    got = await client.get(f"/v1/cases/{w['case']}/focus")
    assert got.status_code == 200
    return str(got.json()["fingerprint"])


async def test_the_fingerprint_setup_serves_is_the_one_the_words_are_used_with(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    seen = await _wired(client, admin, world)
    done = await client.post(url(world, "/apply-words"), json={"seen": seen})
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}


async def test_an_issue_changed_after_it_was_shown_stops_the_words_and_they_wait(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(world["expert"])
    seen = await _wired(client, admin, world)
    added = await client.post(f"/v1/cases/{world['case']}/focus/issues", json={"text": "Whether advice was given"})
    assert added.status_code == 201
    refused = await client.post(url(world, "/apply-words"), json={"seen": seen})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    assert (await client.get(url(world))).json()["waiting_words"] == ["ferritin"]
    versions = admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert versions == (1,)
    again = await client.post(url(world, "/apply-words"), json={"seen": await _shown(client, world)})
    assert again.status_code == 200 and again.json() == {"focus_version": 2, "waiting_words": []}
