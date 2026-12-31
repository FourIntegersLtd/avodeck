"""Slice B, focused review (decision 0048): the spot check covers 100 entries.

- The draw is 100 entries of the pile no search raised, or the whole pile when it is smaller; the size it was meant to
  have is stored with it. It comes in pages (`cursor`, `limit`, `next_cursor`); `answered` and the counts are about
  the whole draw, never the page shown.
- It is refused (409 `not_ready`) while a sort waits, runs or has failed, and until every search the version froze
  has a run record; a search that failed or was off is recorded, so it does not hold the draw up.
- A must-read core entry is never drawn, whatever its pile. An entry raised by a later sort of the same version stays.
- Words are collected during the check (`add-word`) and applied together at the end (`apply-words`, 409
  `not_finished` until every drawn entry has an answer): one call to setup, so one new version, sort and draw. The
  finished check stays on record. Only the named expert may; an outsider gets 404.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from app.features.reader import focus_spot_check, focus_words
from app.features.setup import focus as setup_focus
from tests.http.test_reader_focus_spot_check_routes import app  # noqa: F401
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NOW = "a" * 64  # the fingerprint of the issues shown; what setup makes of it is in its own tests

ROUTES = ["words", "codes", "meaning"]


def snapshot(routes: list[str]) -> dict[str, object]:
    return {"issues": [], "terms": [], "rule_set": 2, "routes": routes, "pack_versions": {}}


def add_run(admin: psycopg.Connection, w: dict[str, Any], route: str, status: str = "ran") -> None:
    admin.execute(
        "insert into app.focus_route_runs (case_id, focus_version_id, route, status, pack_versions, rule_set,"
        " started_at, finished_at) values (%s, %s, %s, %s, '{}', 2, now(), now())",
        (w["case"], w["version"], route, status),
    )


@pytest.fixture
def big(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    """130 entries, ten on a page: 1 raised, 4 in the must-read core but raised by nothing, 125 left to draw from."""
    expert, assistant, viewer, stranger = (seed.person() for _ in range(4))
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    doc = seed.document(case)
    w: dict[str, Any] = {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "version": add_focus_version(admin, case, 1, expert, snapshot(ROUTES)),
        "pages": [seed.page(case, doc, n) for n in range(1, 14)],
        "match": [],
        "core": [],
        "none": [],
    }
    for i in range(130):
        entry = add_entry(admin, case, w["pages"][i // 10], i % 10 + 1)
        group = "match" if i == 0 else "core" if i < 5 else "none"
        w[group].append(str(entry))
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched, core,"
            " core_reason) values (%s, %s, %s, %s, 0, '[]', %s, %s)",
            (
                entry,
                case,
                w["version"],
                "match" if i == 0 else "none",
                group == "core",
                "period" if group == "core" else None,
            ),
        )
    for route in ROUTES:
        add_run(admin, w, route)
    for person in (expert, assistant, viewer, stranger):
        seed.flag("focus_filter", "person", person)
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (case, expert),
    )
    return w


@pytest.fixture
def applied() -> Iterator[list[tuple[uuid.UUID, uuid.UUID, tuple[str, ...]]]]:
    """A stand-in for setup's entry point; it records each call it was given."""
    given: list[tuple[uuid.UUID, uuid.UUID, tuple[str, ...]]] = []

    async def add(
        conn: psycopg.AsyncConnection,
        case_id: uuid.UUID,
        person: uuid.UUID,
        terms: tuple[str, ...],
        *,
        seen: str,
    ) -> int:
        given.append((case_id, person, tuple(terms)))
        return 2

    with focus_words.add_focus_word_entry.override(add):
        yield given


def url(w: dict[str, Any], tail: str = "") -> str:
    return f"/v1/cases/{w['case']}/focus/spot-check{tail}"


def shrink_to(admin: psycopg.Connection, w: dict[str, Any], left: int) -> None:
    gone = w["none"][left:]
    admin.execute("delete from app.entry_focus_scores where entry_id = any(%s::uuid[])", (gone,))
    admin.execute("delete from app.record_entries where id = any(%s::uuid[])", (gone,))
    w["none"] = w["none"][:left]


async def answer_all(client: Any, admin: psycopg.Connection, w: dict[str, Any], ids: list[str]) -> dict[str, Any]:
    for page in w["pages"]:
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 20)",
            (w["case"], page, w["expert"]),
        )
    last: dict[str, Any] = {}
    for n, entry in enumerate(ids):
        given = "relevant" if n == 0 else "not_relevant"
        done = await client.put(url(w, f"/answers/{entry}"), json={"answer": given})
        assert done.status_code == 200, done.text
        last = done.json()
    return last


def test_the_sample_size_is_a_hundred_and_the_old_rule_is_still_named() -> None:
    assert (focus.SPOT_CHECK_SAMPLE_SIZE, focus.SPOT_CHECK_OLD_SAMPLE_SIZE) == (100, 5)


async def test_a_hundred_entries_are_drawn_and_never_a_core_or_raised_one(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    made = (await (await client_for(big["expert"])).post(url(big))).json()
    drawn = {e["id"] for e in made["entries"]}
    assert len(drawn) == 100 and drawn <= set(big["none"])
    assert (made["intended_size"], made["drawn_size"], made["answered_count"]) == (100, 100, 0)
    row = admin.execute(
        "select sample_size, cardinality(entry_ids) from app.focus_spot_checks where case_id = %s", (big["case"],)
    ).fetchone()
    assert row == (100, 100)


async def test_a_smaller_pile_is_drawn_whole_without_its_core_entries(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 12)
    made = (await (await client_for(big["expert"])).post(url(big))).json()
    assert {e["id"] for e in made["entries"]} == set(big["none"])
    assert (made["intended_size"], made["drawn_size"]) == (12, 12)  # the four core entries are not in the pile


async def test_a_lost_entry_is_never_replaced_by_a_core_one(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 6)
    client = await client_for(big["expert"])
    await client.post(url(big))
    shrink_to(admin, big, 5)
    view = (await client.get(url(big))).json()
    assert {e["id"] for e in view["entries"]} == set(big["none"])
    assert (view["intended_size"], view["drawn_size"]) == (5, 5)


@pytest.mark.parametrize("state", ["queued", "running", "paused", "failed"])
async def test_the_draw_is_refused_while_a_sort_is_under_way_or_failed(
    client_for: Any, admin: psycopg.Connection, seed: Seed, big: dict[str, Any], state: str
) -> None:
    job = seed.job(big["case"], kind=focus.SCORE_FOCUS)
    steps = {"queued": [], "running": ["running"]}.get(state, ["running", state])  # as the jobs guard allows
    for step in steps:
        admin.execute("update app.jobs set status = %s where id = %s", (step, job))
    client = await client_for(big["expert"])
    refused = await client.post(url(big))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_ready"
    assert (await client.get(url(big))).json()["drawn"] is False


async def test_the_draw_waits_for_a_record_of_every_search_whatever_it_says(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    admin.execute("delete from app.focus_route_runs where case_id = %s and route <> 'words'", (big["case"],))
    client = await client_for(big["expert"])
    refused = await client.post(url(big))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_ready"
    add_run(admin, big, "codes", "off")
    assert (await client.post(url(big))).status_code == 409  # one search still has no record
    add_run(admin, big, "meaning", "failed")
    assert (await client.post(url(big))).status_code == 200


async def test_a_draw_is_left_alone_while_the_records_are_sorted_again(
    client_for: Any, admin: psycopg.Connection, seed: Seed, big: dict[str, Any]
) -> None:
    client = await client_for(big["expert"])
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    seed.job(big["case"], kind=focus.SCORE_FOCUS)
    admin.execute("delete from app.record_entries where id = %s", (drawn[0],))
    view = (await client.get(url(big))).json()
    assert view["drawn_size"] == 100 and view["answered"] is False
    assert {e["id"] for e in view["entries"]} == set(drawn[1:])  # its replacement waits for the finished sort


async def test_a_drawn_entry_raised_by_a_later_sort_stays_in_the_sample(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    client = await client_for(big["expert"])
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    admin.execute("update app.entry_focus_scores set band = 'match' where entry_id = any(%s::uuid[])", (drawn[:2],))
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'kind' where entry_id = %s", (drawn[2],)
    )
    view = (await client.get(url(big))).json()
    assert {e["id"] for e in view["entries"]} == set(drawn)


async def test_the_sample_comes_in_pages_and_the_counts_are_for_all_of_it(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    client = await client_for(big["expert"])
    whole = (await client.post(url(big))).json()
    assert whole["next_cursor"] is None
    seen: list[str] = []
    cursor: int | None = 0
    while cursor is not None:
        part = (await client.get(url(big), params={"cursor": cursor, "limit": 40})).json()
        assert len(part["entries"]) <= 40 and part["drawn_size"] == 100
        seen += [e["id"] for e in part["entries"]]
        cursor = part["next_cursor"]
    assert seen == [e["id"] for e in whole["entries"]]  # nothing twice, nothing left out
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds)"
        " select %s, page_id, %s, 20 from app.record_entries where id = %s",
        (big["case"], big["expert"], seen[0]),
    )
    one = await client.put(url(big, f"/answers/{seen[0]}"), params={"limit": 1}, json={"answer": "not_relevant"})
    assert [e["id"] for e in one.json()["entries"]] == [seen[0]]
    assert one.json()["answered"] is False and one.json()["answered_count"] == 1
    for bad in ({"limit": 0}, {"limit": 501}, {"cursor": -1}):
        assert (await client.get(url(big), params=bad)).status_code == 422


async def test_the_view_says_how_many_entries_a_check_takes(
    client_for: Any, admin: psycopg.Connection, big: dict[str, Any]
) -> None:
    """The screen says this number in its own sentence. A draw made under the old rule goes on saying its own."""
    client = await client_for(big["expert"])
    assert (await client.get(url(big))).json()["sample_size"] == 100  # before there is a draw
    assert (await client.post(url(big))).json()["sample_size"] == 100
    admin.execute("delete from app.focus_spot_checks where case_id = %s", (big["case"],))
    admin.execute(  # as one made before the size was kept with the draw
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by)"
        " select %s, id, 1, '{}', %s from app.focus_versions where case_id = %s",
        (big["case"], big["expert"], big["case"]),
    )
    assert (await client.get(url(big))).json()["sample_size"] == 5


async def test_a_word_is_no_longer_than_set_up_takes(client_for: Any, applied: list[Any], big: dict[str, Any]) -> None:
    """One too long is refused when it is typed, in plain words, not when the whole check is finished."""
    assert focus_spot_check.MAX_WORD_LENGTH == setup_focus.MAX_WORD_LENGTH == 60
    client = await client_for(big["expert"])
    await client.post(url(big))
    assert (await client.post(url(big, "/add-word"), json={"term": f" {'a' * 60} "})).status_code == 200
    for length in (61, 101, 400):
        refused = await client.post(url(big, "/add-word"), json={"term": "b" * length})
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"
        assert refused.json()["error"]["message"] == "Please keep the word or phrase to 60 characters or fewer."
    assert (await client.get(url(big))).json()["waiting_words"] == ["a" * 60]


async def test_words_are_collected_and_applied_once_when_the_check_is_finished(
    client_for: Any, admin: psycopg.Connection, api_db: Database, applied: list[Any], big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 3)
    client = await client_for(big["expert"])
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    first = await client.post(url(big, "/add-word"), json={"term": " ferritin "})
    assert first.status_code == 200 and first.json() == {"focus_version": 1, "waiting_words": ["ferritin"]}
    await client.post(url(big, "/add-word"), json={"term": "Ferritin"})  # the same word again adds nothing
    both = await client.post(url(big, "/add-word"), json={"term": "pallor"})
    assert both.json()["waiting_words"] == ["ferritin", "pallor"]
    assert applied == []  # nothing is sorted again while the check goes on
    early = await client.post(url(big, "/apply-words"), json={"seen": NOW})
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_finished"

    last = await answer_all(client, admin, big, drawn)
    assert last["answered"] is True and last["waiting_words"] == ["ferritin", "pallor"]
    done = await client.post(url(big, "/apply-words"), json={"seen": NOW})
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}
    assert applied == [(big["case"], big["expert"], ("ferritin", "pallor"))]  # one call, so one sort and one draw
    assert (await client.post(url(big, "/apply-words"), json={"seen": NOW})).status_code == 409  # they are applied once
    assert (await client.post(url(big, "/add-word"), json={"term": "late"})).status_code == 409
    assert (await client.get(url(big))).json()["waiting_words"] == []

    big["version"] = add_focus_version(admin, big["case"], 2, big["expert"], snapshot(ROUTES))  # what setup makes
    assert (await client.get(url(big))).json()["drawn"] is False  # the new version needs its own sample
    async with api_db.request(scope_for(big["expert"])) as conn:
        (kept,) = await focus.spot_check_history(conn, big["case"])
    assert (kept.version, kept.done, kept.relevant, kept.not_relevant) == (1, True, 1, 2)


async def test_applying_words_twice_at_the_same_moment_calls_setup_once(
    client_for: Any, admin: psycopg.Connection, applied: list[Any], big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 1)
    client = await client_for(big["expert"])
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    await client.post(url(big, "/add-word"), json={"term": "ferritin"})
    await answer_all(client, admin, big, drawn)
    two = await asyncio.gather(*(client.post(url(big, "/apply-words"), json={"seen": NOW}) for _ in range(2)))
    assert sorted(r.status_code for r in two) == [200, 409] and len(applied) == 1


async def test_words_need_a_draw_and_at_least_one_word(
    client_for: Any, admin: psycopg.Connection, applied: list[Any], big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 1)
    client = await client_for(big["expert"])
    for tail, body in (("/add-word", {"term": "ferritin"}), ("/apply-words", {"seen": NOW})):
        assert (await client.post(url(big, tail), json=body)).status_code == 404, tail  # nothing drawn yet
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    await answer_all(client, admin, big, drawn)
    empty = await client.post(url(big, "/apply-words"), json={"seen": NOW})
    assert empty.status_code == 409 and empty.json()["error"]["code"] == "no_words"
    assert applied == []


async def test_applying_says_not_available_until_setup_provides_it_and_keeps_the_words(
    client_for: Any, admin: psycopg.Connection, applied: list[Any], big: dict[str, Any]
) -> None:
    shrink_to(admin, big, 1)
    client = await client_for(big["expert"])
    drawn = [e["id"] for e in (await client.post(url(big))).json()["entries"]]
    await client.post(url(big, "/add-word"), json={"term": "ferritin"})
    await answer_all(client, admin, big, drawn)
    with focus_words.add_focus_word_entry.override(None):  # type: ignore[arg-type]
        gone = await client.post(url(big, "/apply-words"), json={"seen": NOW})
    assert gone.status_code == 503 and gone.json()["error"]["code"] == "not_available"
    assert (await client.get(url(big))).json()["waiting_words"] == ["ferritin"]


async def test_only_the_named_expert_applies_words(client_for: Any, applied: list[Any], big: dict[str, Any]) -> None:
    await (await client_for(big["expert"])).post(url(big))
    for who, status in (("assistant", 403), ("viewer", 403), ("stranger", 404)):
        assert (
            await (await client_for(big[who])).post(url(big, "/apply-words"), json={"seen": NOW})
        ).status_code == status, who
    assert applied == []
