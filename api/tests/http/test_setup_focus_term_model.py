"""Screen 06b with the term model (P3a): a word two topics offer is two rows, ticking changes the tick only, and a
confirm still searches for each word once. Fixture packs, made-up words."""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.features.setup.routes_focus import add_focus_words
from tests.http.test_setup_focus_confirm import confirm, give_period
from tests.http.test_setup_questions_routes import app, crypto, storage, url  # noqa: F401
from tests.support.db import ClientFor, scope_for
from tests.support.focus import add_focus_issue, add_focus_version
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]
ONE = "Whether zzalpha was recognised"
BOTH_TOPICS = "Whether zzalpha and zzbeta were recognised"
ALPHA, BETA = "zz_alpha_topic", "zz_beta_topic"


@pytest.fixture(autouse=True)
def fixture_packs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app reads the fixture packs too (it takes `default_library()` when it is built)."""
    monkeypatch.setenv("PACKS_DIR", f"{LAUNCH_ROOT}{os.pathsep}{FIXTURE_ROOT}")


@pytest.fixture
def world(seed: Seed) -> World:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    seed.admin.execute("update app.people set focus_review_default = true where id = %s", (expert,))
    case = seed.case(org, expert, status="active", packs=FIXTURE.case_row())
    seed.flag("focus_filter", "person", expert)
    return {"expert": expert, "case": case}


@pytest.fixture
def _period(world: World, admin: psycopg.Connection) -> Iterator[None]:
    give_period(admin, world)
    yield


async def issue_of(client: Any, world: World, text: str = BOTH_TOPICS) -> dict[str, Any]:
    made = await client.post(url(world, "focus/issues"), json={"text": text})
    assert made.status_code == 201
    found: dict[str, Any] = made.json()
    return found


async def terms(client: Any, world: World) -> list[dict[str, Any]]:
    got = (await client.get(url(world, "focus"))).json()
    return [t for i in got["issues"] for t in i["terms"]]


def named(found: list[dict[str, Any]], word: str) -> list[dict[str, Any]]:
    return [t for t in found if t["term"] == word]


async def tick(client: Any, world: World, term: dict[str, Any], ticked: bool = True) -> dict[str, Any]:
    done = await client.patch(
        url(world, f"focus/terms/{term['id']}"),
        json={"ticked": ticked},
        headers={"if-match": f'"{term["version"]}"'},
    )
    assert done.status_code == 200
    found: dict[str, Any] = done.json()
    return found


async def reword(client: Any, world: World, issue: str, text: str) -> None:
    got = (await client.get(url(world, "focus"))).json()
    version = next(i["version"] for i in got["issues"] if i["id"] == issue)
    done = await client.patch(
        url(world, f"focus/issues/{issue}"), json={"text": text}, headers={"if-match": f'"{version}"'}
    )
    assert done.status_code == 200


def rows(admin: psycopg.Connection, world: World, word: str) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select pack_topic_key, origin, status, strength, auto from app.focus_terms"
        " where case_id = %s and lower(term) = %s order by pack_topic_key",
        (world["case"], word),
    ).fetchall()


def snapshot(admin: psycopg.Connection, world: World) -> list[dict[str, Any]]:
    row = admin.execute(
        "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (world["case"],)
    ).fetchone()
    assert row is not None
    found: list[dict[str, Any]] = row[0]["terms"]
    return found


async def test_get_focus_lists_a_shared_word_once_per_topic_with_strength_auto_and_enabled_by_expert(
    client_for: ClientFor, world: World
) -> None:
    client = await client_for(world["expert"])
    await issue_of(client, world)
    assert [
        (t["topic_key"], t["strength"], t["auto"], t["enabled_by_expert"], t["ticked"])
        for t in named(await terms(client, world), "zzshared")
    ] == [(ALPHA, "strong", True, False, False), (BETA, "weak", False, False, False)]


async def test_ticking_a_weak_word_sets_enabled_by_expert_and_leaves_it_weak(
    client_for: ClientFor, world: World
) -> None:
    client = await client_for(world["expert"])
    await issue_of(client, world)
    weak = named(await terms(client, world), "zzshared")[1]
    done = await tick(client, world, weak)
    assert (done["strength"], done["enabled_by_expert"], done["topic_key"]) == ("weak", True, BETA)
    assert [t["enabled_by_expert"] for t in named(await terms(client, world), "zzshared")] == [False, True]


async def test_typing_a_word_two_topics_offer_ticks_both_rows_and_adds_no_third(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world)
    path = url(world, f"focus/issues/{issue['id']}/terms")
    assert (await client.post(path, json={"term": "ZZShared"})).status_code == 201
    assert rows(admin, world, "zzshared") == [
        (ALPHA, "pack", "accepted", "strong", True),
        (BETA, "pack", "accepted", "weak", False),
    ]
    assert (await client.post(path, json={"term": "zzshared"})).status_code == 409


async def test_typing_an_offered_word_on_an_issue_nobody_has_touched_ticks_the_pack_rows(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], text=BOTH_TOPICS)
    before = (await client.get(url(world, "focus"))).json()["fingerprint"]
    added = await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "zzshared"})
    assert added.status_code == 201 and added.json()["origin"] == "pack"
    assert [r[:3] for r in rows(admin, world, "zzshared")] == [
        (ALPHA, "pack", "accepted"),
        (BETA, "pack", "accepted"),
    ]
    assert (await client.get(url(world, "focus"))).json()["fingerprint"] != before


async def test_typing_a_word_no_topic_offers_adds_one_weak_expert_row(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world)
    added = await client.post(url(world, f"focus/issues/{issue['id']}/terms"), json={"term": "zzmine"})
    assert added.status_code == 201
    got = added.json()
    assert (got["strength"], got["auto"], got["enabled_by_expert"], got["origin"]) == ("weak", False, True, "expert")
    assert rows(admin, world, "zzmine") == [(None, "expert", "accepted", "weak", False)]


async def test_confirm_snapshot_holds_each_word_once_per_issue_with_the_first_rows_attributes(
    client_for: ClientFor, world: World, admin: psycopg.Connection, _period: None
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world)
    await client.post(url(world, f"focus/issues/{issue['id']}/terms"), json={"term": "zzshared"})
    done = await confirm(client, world)
    assert done.status_code == 200 and done.json()["words"] == 1
    (term,) = snapshot(admin, world)
    assert (term["term"], term["pack_topic_key"], term["strength"], term["auto"]) == ("zzshared", ALPHA, "strong", True)
    assert term["guards"] == {"not_followed_by": ["zznote"], "exact_only": True}
    assert term["strength_conditions"] == {"requires_nearby": ["zzcount"], "requires_kind": ["measurement"]}
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is False


async def test_adding_a_second_topic_for_a_word_changes_no_searched_word_in_the_snapshot(
    client_for: ClientFor, world: World, admin: psycopg.Connection, _period: None
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world, ONE)
    await tick(client, world, named(await terms(client, world), "zzshared")[0])
    assert (await confirm(client, world)).status_code == 200
    before = [(t["issue_id"], t["term"]) for t in snapshot(admin, world)]
    await reword(client, world, issue["id"], BOTH_TOPICS)
    await tick(client, world, named(await terms(client, world), "zzshared")[1])
    assert (await confirm(client, world)).json()["version"] == 2
    assert [(t["issue_id"], t["term"]) for t in snapshot(admin, world)] == before
    assert snapshot(admin, world)[0]["pack_topic_key"] == ALPHA


async def test_reword_retires_by_topic_row_and_rewording_back_restores_it(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world)
    await client.post(url(world, f"focus/issues/{issue['id']}/terms"), json={"term": "zzshared"})
    await reword(client, world, issue["id"], ONE)
    assert [r[:3] for r in rows(admin, world, "zzshared")] == [(ALPHA, "pack", "accepted"), (BETA, "pack", "removed")]
    await reword(client, world, issue["id"], BOTH_TOPICS)
    assert [(t["topic_key"], t["ticked"]) for t in named(await terms(client, world), "zzshared")] == [
        (ALPHA, True),
        (BETA, False),
    ]


async def test_words_from_a_spot_check_tick_the_pack_rows_and_add_no_expert_row(
    client_for: ClientFor, world: World, admin: psycopg.Connection, api_db: Database, _period: None
) -> None:
    client = await client_for(world["expert"])
    add_focus_issue(admin, world["case"], text=BOTH_TOPICS)
    seen = (await client.get(url(world, "focus"))).json()["fingerprint"]
    async with api_db.request(scope_for(world["expert"])) as conn:
        await add_focus_words(conn, world["case"], world["expert"], ("zzshared",), seen=seen)
    assert [r[:3] for r in rows(admin, world, "zzshared")] == [
        (ALPHA, "pack", "accepted"),
        (BETA, "pack", "accepted"),
    ]


async def test_a_version_confirmed_before_the_new_attributes_is_no_change(
    client_for: ClientFor, world: World, admin: psycopg.Connection, _period: None
) -> None:
    client = await client_for(world["expert"])
    await issue_of(client, world, ONE)
    await tick(client, world, named(await terms(client, world), "zzshared")[0])
    assert (await confirm(client, world)).status_code == 200
    old = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert old is not None
    new = ("strength", "auto", "guards", "strength_conditions")
    trimmed = {**old[0], "terms": [{k: v for k, v in t.items() if k not in new} for t in old[0]["terms"]]}
    add_focus_version(admin, world["case"], 2, world["expert"], trimmed)
    got = (await client.get(url(world, "focus"))).json()
    assert (got["pending_changes"], got["packs_updated"]) == (False, False)


async def test_a_word_the_packs_moved_to_another_topic_is_confirmed_with_that_topics_attributes(
    client_for: ClientFor, world: World, admin: psycopg.Connection, _period: None
) -> None:
    """The version names the topic the word belongs to now: never that topic with another topic's strength or guards."""
    client = await client_for(world["expert"])
    issue = await issue_of(client, world, "Whether zzbeta was recognised")
    admin.execute(
        "insert into app.focus_terms (case_id, issue_id, term, origin, pack_topic_key, auto, strength, guards)"
        " values (%s, %s, 'zzshared', 'pack', 'zz_earlier_topic', true, 'strong', '{\"exact_only\": true}')",
        (world["case"], issue["id"]),
    )
    earlier = next(t for t in named(await terms(client, world), "zzshared") if t["topic_key"] == "zz_earlier_topic")
    await tick(client, world, earlier)
    assert (await confirm(client, world)).status_code == 200
    (term,) = snapshot(admin, world)
    assert (term["id"], term["pack_topic_key"]) == (earlier["id"], BETA)
    assert (term["strength"], term["auto"], term["guards"], term["strength_conditions"]) == ("weak", False, {}, {})


async def test_rewording_to_the_other_topic_of_a_ticked_word_keeps_the_word_searched(
    client_for: ClientFor, world: World, admin: psycopg.Connection, _period: None
) -> None:
    """The new wording still brings the word in, so the expert's tick stays with it, on the row of the topic left."""
    client = await client_for(world["expert"])
    issue = await issue_of(client, world, ONE)
    await tick(client, world, named(await terms(client, world), "zzshared")[0])
    await reword(client, world, issue["id"], "Whether zzbeta was recognised")
    assert [r[:4] for r in rows(admin, world, "zzshared")] == [
        (ALPHA, "pack", "removed", "strong"),
        (BETA, "pack", "accepted", "weak"),
    ]
    assert (await confirm(client, world)).status_code == 200
    (term,) = snapshot(admin, world)
    assert (term["term"], term["pack_topic_key"], term["chosen"]) == ("zzshared", BETA, "ticked")
    await reword(client, world, issue["id"], ONE)  # and back: the row an earlier reword took away
    assert [r[2] for r in rows(admin, world, "zzshared")] == ["accepted", "removed"]
    await reword(client, world, issue["id"], "Whether nothing known was recognised")
    assert [r[2] for r in rows(admin, world, "zzshared")] == ["removed", "removed"]


async def test_a_spot_check_word_typed_at_the_same_moment_elsewhere_is_one_row_and_no_error(
    client_for: ClientFor, world: World, admin: psycopg.Connection, api_db: Database, _period: None
) -> None:
    client = await client_for(world["expert"])
    issue = await issue_of(client, world)
    seen = (await client.get(url(world, "focus"))).json()["fingerprint"]

    async def apply() -> None:
        async with api_db.request(scope_for(world["expert"])) as conn:
            await add_focus_words(conn, world["case"], world["expert"], ("zzmine",), seen=seen)

    with psycopg.connect(admin.info.dsn, password=admin.info.password) as other:
        other.execute(
            "insert into app.focus_terms (case_id, issue_id, term, origin, status, chosen)"
            " values (%s, %s, 'zzmine', 'expert', 'accepted', 'typed')",
            (world["case"], issue["id"]),
        )
        applying = asyncio.create_task(apply())
        for _ in range(100):  # until it waits for the other connection's row
            await asyncio.sleep(0.05)
            waiting = admin.execute("select 1 from pg_locks where not granted").fetchone()
            if waiting or applying.done():
                break
        assert waiting and not applying.done()
        other.commit()
        await applying
    assert rows(admin, world, "zzmine") == [(None, "expert", "accepted", "weak", False)]
