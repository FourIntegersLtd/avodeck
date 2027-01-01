"""Slice B, focused review (decision 0039, flag `focus_filter`): the spot check of the "not matched" pile.

- `POST /v1/cases/{id}/focus/spot-check`: draws a seeded random sample of entries from the `none` pile of the current
  focus version (100, or all of them when fewer; five here, see `world`) and keeps it, one draw per version; asking
again returns the same draw.
  409 `not_ready` until the version has been scored. `GET` reads the draw (never creates it).
- `PUT /v1/cases/{id}/focus/spot-check/answers/{entry_id}` `{answer: relevant | not_relevant}`: the named expert
  marks an entry; a "relevant" answer says `offer_add_word` (only while setup provides the add-a-word entry point).
  The expert must have read the entry's page first (409 `not_read`). An answer is final (409 to change it, also when
  two requests race); an entry that was not drawn is 404. Once every drawn entry has an answer the draw is `answered`.
- The draw waits (409 `not_ready`) while any entry has no score for the version, so it can include the entries
  sorted late.
- `POST /v1/cases/{id}/focus/spot-check/add-word` `{term}`: keeps a word until the check is finished (decision 0048);
  `apply-words` then hands them all to the setup slice's entry point (`focus_words.add_focus_word_entry`) at once,
  which makes the next focus version and queues scoring. 503 `not_available` while nothing implements it. Tests here
  use a stub.
- Only the named expert answers or adds a word (`focus.spot_check`): 403 for others who can see the case, 404 for
  anyone else. Flag off: 404.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.features.reader import focus_spot_check, focus_words
from app.features.reader.focus_spot_check import draw_entries
from tests.http.test_reader_focus_piles_routes import version_words
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.files import build_app
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NOW = "a" * 64  # the fingerprint of the issues shown; what setup makes of it is in its own tests

CRYPTO = CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
def added() -> Iterator[list[tuple[uuid.UUID, uuid.UUID, tuple[str, ...]]]]:
    """A stand-in for the setup slice's add-a-word entry point; it records what it was asked."""
    given: list[tuple[uuid.UUID, uuid.UUID, tuple[str, ...]]] = []

    async def add(
        conn: psycopg.AsyncConnection,
        case_id: uuid.UUID,
        person: uuid.UUID,
        terms: tuple[str, ...],
        *,
        seen: str,
    ) -> int:
        given.append((case_id, person, terms))
        return 2

    with focus_words.add_focus_word_entry.override(add):
        yield given


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(focus_spot_check, "SAMPLE_SIZE", 5)  # the pile here holds 8; 100 is tested in `.._hundred.py`
    expert, assistant, viewer, stranger = seed.person(), seed.person(), seed.person(), seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    doc = seed.document(case)
    version = add_focus_version(admin, case, 1, expert)
    entries: dict[str, list[uuid.UUID]] = {"none": [], "match": []}
    page_of: dict[uuid.UUID, uuid.UUID] = {}
    for n in range(1, 10):
        band = "match" if n == 1 else "none"
        page = seed.page(case, doc, n)
        entry = add_entry(admin, case, page, 1)
        page_of[entry] = page
        entries[band].append(entry)
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, %s, 0, '[]')",
            (entry, case, version, band),
        )
    for person in (expert, assistant, viewer, stranger):
        seed.flag("focus_filter", "person", person)
    admin.execute(  # the expert's own choice for the case: on (the flag alone no longer turns focused review on)
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (case, expert),
    )
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "entries": entries,
        "page_of": page_of,
        "version": version,
        "doc": doc,
    }


def url(w: dict[str, Any], tail: str = "") -> str:
    return f"/v1/cases/{w['case']}/focus/spot-check{tail}"


def read_page(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID) -> None:
    """The person has read the page's current picture (a row in the read log, as the reader writes it)."""
    current = "select id from app.page_source_versions where page_id = %s and superseded_at is null"
    if admin.execute(current, (page,)).fetchone() is None:
        version_words(admin, case, page)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
        " select %s, %s, %s, 20, id from app.page_source_versions where page_id = %s and superseded_at is null",
        (case, page, person, page),
    )


def read_pages(admin: psycopg.Connection, w: dict[str, Any], person: uuid.UUID, entry_ids: list[str]) -> None:
    """The person has read the pages of these entries."""
    for entry_id in entry_ids:
        read_page(admin, w["case"], w["page_of"][uuid.UUID(entry_id)], person)


def test_the_draw_is_seeded_and_repeatable() -> None:
    ids = [uuid.UUID(int=n) for n in range(1, 21)]
    first = draw_entries(ids, seed=7, size=5)
    assert len(first) == 5 and len(set(first)) == 5 and set(first) <= set(ids)
    assert draw_entries(list(reversed(ids)), seed=7, size=5) == first  # the order the entries arrive in does not matter
    assert draw_entries(ids, seed=8, size=5) != first
    assert draw_entries(ids[:3], seed=7, size=5) == sorted(ids[:3])  # fewer than the sample: all of them


async def test_a_draw_comes_only_from_the_none_pile_and_is_kept(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(url(world))).json() == {
        "drawn": False,
        "answered": False,
        "focus_version": 1,
        "entries": [],
        "sample_size": 5,  # how many a draw takes: the screen says this number, never its own
    }
    made = (await client.post(url(world))).json()
    assert made["drawn"] is True and made["answered"] is False and len(made["entries"]) == 5
    drawn = {e["id"] for e in made["entries"]}
    assert drawn <= {str(e) for e in world["entries"]["none"]}
    assert str(world["entries"]["match"][0]) not in drawn
    assert all(e["answer"] is None for e in made["entries"])
    assert set(made["entries"][0]) == {
        *("id", "kind", "event_date", "date_basis", "first_page", "last_page", "answer", "read"),
    }
    assert all(e["read"] is False for e in made["entries"])
    assert all(e["kind"] is None and e["event_date"] is None and e["date_basis"] is None for e in made["entries"])
    again = (await client.post(url(world))).json()
    assert {e["id"] for e in again["entries"]} == drawn
    assert (await client.get(url(world))).json()["entries"] == made["entries"]
    rows = admin.execute(
        "select count(*), min(seed) is not null from app.focus_spot_checks where case_id = %s", (world["case"],)
    ).fetchone()
    assert rows == (1, True)


async def test_the_not_ready_state_refuses_a_draw(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    admin.execute("delete from app.entry_focus_scores where case_id = %s", (world["case"],))
    client = await client_for(world["expert"])
    refused = await client.post(url(world))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_ready"


async def test_the_expert_answers_each_entry_once_and_a_relevant_one_offers_a_word(
    client_for: Any, admin: psycopg.Connection, added: list[Any], world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn)
    first = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})
    assert first.status_code == 200
    assert first.json()["offer_add_word"] is True and first.json()["answered"] is False
    assert [e["answer"] for e in first.json()["entries"] if e["id"] == drawn[0]] == ["relevant"]
    same = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})
    assert same.status_code == 200
    changed = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "not_relevant"})
    assert changed.status_code == 409
    last = None
    for entry in drawn[1:]:
        last = await client.put(url(world, f"/answers/{entry}"), json={"answer": "not_relevant"})
        assert last.json()["offer_add_word"] is False
    assert last is not None and last.json()["answered"] is True


async def test_an_entry_that_was_not_drawn_is_404_and_a_bad_answer_is_422(
    client_for: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world))
    not_drawn = world["entries"]["match"][0]
    assert (await client.put(url(world, f"/answers/{not_drawn}"), json={"answer": "relevant"})).status_code == 404
    drawn = (await client.post(url(world))).json()["entries"][0]["id"]
    assert (await client.put(url(world, f"/answers/{drawn}"), json={"answer": "maybe"})).status_code == 422


async def test_only_the_named_expert_answers_or_adds_a_word(
    client_for: Any, added: list[Any], world: dict[str, Any]
) -> None:
    expert = await client_for(world["expert"])
    drawn = (await expert.post(url(world))).json()["entries"][0]["id"]
    for who, status in (("assistant", 403), ("viewer", 403), ("stranger", 404)):
        client = await client_for(world[who])
        assert (await client.post(url(world))).status_code == status, who
        assert (await client.put(url(world, f"/answers/{drawn}"), json={"answer": "relevant"})).status_code == status, (
            who
        )
        assert (await client.post(url(world, "/add-word"), json={"term": "ferritin"})).status_code == status, who
    assert added == []
    assert (await (await client_for(world["viewer"])).get(url(world))).status_code == 200  # viewers may look


async def test_adding_a_word_goes_through_the_setup_entry_point(
    client_for: Any, admin: psycopg.Connection, added: list[Any], world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    kept = await client.post(url(world, "/add-word"), json={"term": "ferritin"})
    assert kept.status_code == 200 and kept.json() == {"focus_version": 1, "waiting_words": ["ferritin"]}
    assert added == []  # applied together at the end of the check, not one sort for each word (decision 0048)
    read_pages(admin, world, world["expert"], drawn)
    for entry in drawn:
        await client.put(url(world, f"/answers/{entry}"), json={"answer": "not_relevant"})
    done = await client.post(url(world, "/apply-words"), json={"seen": NOW})
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}
    assert added == [(world["case"], world["expert"], ("ferritin",))]
    assert (await client.post(url(world, "/add-word"), json={"term": " "})).status_code == 422


async def test_adding_a_word_says_not_available_until_setup_provides_it(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    with focus_words.add_focus_word_entry.override(None):  # type: ignore[arg-type]
        gone = await client.post(url(world, "/add-word"), json={"term": "ferritin"})
    assert gone.status_code == 503 and gone.json()["error"]["code"] == "not_available"


async def test_with_the_flag_off_the_routes_are_not_there(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    admin.execute(
        "update app.feature_flags set enabled = false where key = 'focus_filter' and scope_id = %s", (world["expert"],)
    )
    client = await client_for(world["expert"])
    assert (await client.get(url(world))).status_code == 404
    assert (await client.post(url(world))).status_code == 404


async def test_an_entry_whose_page_was_not_read_cannot_be_answered(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    refused = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "not_relevant"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_read"
    # somebody else having read the page does not count
    read_pages(admin, world, world["assistant"], drawn[:1])
    assert (await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "not_relevant"})).status_code == 409
    row = admin.execute("select answers from app.focus_spot_checks where case_id = %s", (world["case"],)).fetchone()
    assert row == ({},)
    read_pages(admin, world, world["expert"], drawn[:1])
    done = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "not_relevant"})
    assert done.status_code == 200
    assert [e["read"] for e in done.json()["entries"] if e["id"] == drawn[0]] == [True]
    assert [e["read"] for e in done.json()["entries"] if e["id"] != drawn[0]] == [False] * 4


async def test_a_relevant_answer_does_not_offer_a_word_while_setup_cannot_add_one(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn)
    with focus_words.add_focus_word_entry.override(None):  # type: ignore[arg-type]
        got = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})
    assert got.status_code == 200 and got.json()["offer_add_word"] is False
    assert [e["answer"] for e in got.json()["entries"] if e["id"] == drawn[0]] == ["relevant"]


async def test_two_different_answers_at_the_same_moment_give_409_not_500(
    client_for: Any, admin: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = [e["id"] for e in (await client.post(url(world))).json()["entries"]]
    read_pages(admin, world, world["expert"], drawn)
    assert (await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "relevant"})).status_code == 200
    real = focus_spot_check.find

    async def stale(conn: Any, case_id: uuid.UUID, version_id: uuid.UUID) -> dict[str, Any] | None:
        draw = await real(conn, case_id, version_id)  # what the other request saw before the first answer landed
        return None if draw is None else {**draw, "answers": {}}

    monkeypatch.setattr(focus_spot_check, "find", stale)
    clash = await client.put(url(world, f"/answers/{drawn[0]}"), json={"answer": "not_relevant"})
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "conflict"
    row = admin.execute("select answers from app.focus_spot_checks where case_id = %s", (world["case"],)).fetchone()
    assert row == ({drawn[0]: "relevant"},)


async def test_an_entry_of_a_quarantined_page_is_never_drawn(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    held = world["entries"]["none"][:6]
    for entry in held:
        admin.execute("update app.pages set quarantined = true where id = %s", (world["page_of"][entry],))
    made = (await (await client_for(world["expert"])).post(url(world))).json()
    assert {e["id"] for e in made["entries"]} == {str(e) for e in world["entries"]["none"][6:]}


async def test_the_draw_waits_while_entries_have_no_score_and_then_can_include_them(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    fresh = add_entry(admin, world["case"], seed.page(world["case"], world["doc"], 10), 1)  # made after the sorting
    client = await client_for(world["expert"])
    refused = await client.post(url(world))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_ready"
    assert (await client.get(url(world))).json()["drawn"] is False
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, 'none', 0, '[]')",
        (fresh, world["case"], world["version"]),
    )
    got = await client.post(url(world))
    assert got.status_code == 200 and len(got.json()["entries"]) == 5


async def test_the_log_holds_ids_and_answers_only(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    drawn = (await client.post(url(world))).json()["entries"][0]["id"]
    read_pages(admin, world, world["expert"], [drawn])
    await client.put(url(world, f"/answers/{drawn}"), json={"answer": "not_relevant"})
    row = admin.execute("select answers from app.focus_spot_checks where case_id = %s", (world["case"],)).fetchone()
    assert row is not None and row[0] == {drawn: "not_relevant"}


async def test_a_drawn_entry_whose_date_needs_checking_says_so(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    for entry_id in world["entries"]["none"]:
        admin.execute("update app.record_entries set date_basis = 'please_check' where id = %s", (entry_id,))
    client = await client_for(world["expert"])
    made = (await client.post(url(world))).json()
    assert {(e["kind"], e["date_basis"]) for e in made["entries"]} == {(None, None)}  # not before the page is read
    for drawn in made["entries"]:
        page = world["page_of"][uuid.UUID(drawn["id"])]
        version_words(admin, world["case"], page)
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
            " select %s, page_id, %s, 20, id from app.page_source_versions where page_id = %s"
            " and superseded_at is null",
            (world["case"], world["expert"], page),
        )
    got = (await client.get(url(world))).json()["entries"]
    assert {e["date_basis"] for e in got} == {"please_check"} and all(e["kind"] for e in got)
