"""Slice B, focused review, audit row R10-13: using the words of a spot check also confirms the issues as they stand.

- The screen sends what it showed as `seen` (the `fingerprint` of `GET /focus`, as setup's own confirm takes it) and
  the route hands it to setup with the words, so setup can refuse what the expert was not shown.
- When setup says it has changed (409 `focus_changed`) nothing is applied: the words go on waiting, and the same check
  can be tried again. A `seen` that is not a fingerprint is refused before setup is asked.
- With no body it is as it was.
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
from tests.http.test_reader_focus_spot_check_routes import app  # noqa: F401

pytestmark = pytest.mark.anyio

NOW, OLD = "a" * 64, "b" * 64


@pytest.fixture
def given() -> Iterator[list[dict[str, Any]]]:
    """A stand-in for setup, whose issues have the fingerprint `NOW`: what each call sent besides the case."""
    calls: list[dict[str, Any]] = []

    async def add(
        conn: psycopg.AsyncConnection, case_id: uuid.UUID, person: uuid.UUID, terms: tuple[str, ...], **more: Any
    ) -> int:
        calls.append({"terms": terms, **more})
        if more.get("seen", NOW) != NOW:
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


@pytest.mark.parametrize("body", [{"seen": "not a fingerprint"}, {"seen": NOW, "terms": ["pallor"]}])
async def test_anything_else_is_refused_before_setup_is_asked(
    client_for: Any,
    admin: psycopg.Connection,
    given: list[dict[str, Any]],
    big: dict[str, Any],  # noqa: F811
    body: dict[str, Any],
) -> None:
    client = await client_for(big["expert"])
    await _finished(client, admin, big)
    assert (await client.post(url(big, "/apply-words"), json=body)).status_code == 422
    assert given == []


async def test_with_no_body_it_is_as_it_was(
    client_for: Any,
    admin: psycopg.Connection,
    given: list[dict[str, Any]],
    big: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(big["expert"])
    await _finished(client, admin, big)
    assert (await client.post(url(big, "/apply-words"))).status_code == 200
    assert given == [{"terms": ("ferritin",)}]
