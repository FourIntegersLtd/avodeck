"""Screen 06b: a suggested word is used only if the expert saw it and ticked it (audit row FR-02).

A letter issue nobody has touched shows the words the pack has for its wording, unticked, before anything is
confirmed. Confirming records exactly the words shown as ticked: it ticks nothing and adds nothing. Each word of a
version says what the expert did with it (`chosen`): `typed` for a word of their own, `ticked` for a word the pack or
the model suggested. A version recorded before this has no `chosen`, because nobody can say so for its words.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from app.core.packs import load_library
from app.features.setup.focus import pack_terms
from tests.http.test_setup_focus_confirm import arrange, focus_on, give_period  # noqa: F401
from tests.http.test_setup_focus_terms import UNCOVERED, WORDING
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue
from tests.support.packs import FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]
PACK_WORDS = [w for _, w in pack_terms(load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*LAUNCH.codes), WORDING)]


async def shown(client: Any, world: World) -> dict[int, list[dict[str, Any]]]:
    got = await client.get(url(world, "focus"))
    assert got.status_code == 200
    return {i["number"]: i["terms"] for i in got.json()["issues"]}


def snapshot(admin: psycopg.Connection, world: World) -> dict[str, Any]:
    row = admin.execute(
        "select snapshot from app.focus_versions where case_id = %s order by version desc limit 1", (world["case"],)
    ).fetchone()
    assert row is not None
    found: dict[str, Any] = row[0]
    return found


async def tick(client: Any, world: World, term: dict[str, Any], ticked: bool = True) -> Any:
    return await client.patch(
        url(world, f"focus/terms/{term['id']}"),
        json={"ticked": ticked},
        headers={"if-match": f'"{term["version"]}"'},
    )


async def test_a_letter_issue_shows_its_pack_words_unticked_before_anything_is_confirmed(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    add_focus_issue(admin, world["case"], number=1, text=WORDING)
    add_focus_issue(admin, world["case"], number=2, text=UNCOVERED)
    add_focus_issue(admin, world["case"], number=3, text=WORDING, status="removed")
    client = await client_for(world["expert"])
    terms = await shown(client, world)
    assert [t["term"] for t in terms[1]] == PACK_WORDS
    assert {(t["origin"], t["status"], t["ticked"], t["version"]) for t in terms[1]} == {
        ("pack", "suggested", False, 1)
    }
    assert terms[2] == [] and terms[3] == []


async def test_confirming_neither_ticks_nor_adds_a_word(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    """Two letter issues with nothing ticked and one word typed on a third: the version holds that one word."""
    give_period(admin, world)
    add_focus_issue(admin, world["case"], number=1, text=WORDING)
    add_focus_issue(admin, world["case"], number=2, text=WORDING + " by the practice")
    own = add_focus_issue(admin, world["case"], number=3, origin="expert", text=UNCOVERED)
    client = await client_for(world["expert"])
    typed = await client.post(url(world, f"focus/issues/{own}/terms"), json={"term": "blood count"})
    assert typed.status_code == 201
    before = await shown(client, world)
    done = await client.post(url(world, "focus/confirm"))
    assert done.status_code == 200 and done.json()["words"] == 1
    assert await shown(client, world) == before  # the words on the screen are as the expert left them
    assert [t["term"] for t in snapshot(admin, world)["terms"]] == ["blood count"]
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is False
    accepted = admin.execute(
        "select term from app.focus_terms where case_id = %s and status = 'accepted'", (world["case"],)
    ).fetchall()
    assert accepted == [("blood count",)]


async def test_a_word_shown_on_an_untouched_letter_issue_can_be_ticked_and_unticked(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    give_period(admin, world)
    issue = add_focus_issue(admin, world["case"], number=1, text=WORDING)
    client = await client_for(world["expert"])
    first, second, *_ = (await shown(client, world))[1]
    left = await tick(client, world, first, ticked=False)  # already unticked: nothing to keep
    assert left.status_code == 200 and left.json() == first
    on = await tick(client, world, second)
    assert on.status_code == 200
    assert (on.json()["id"], on.json()["term"], on.json()["ticked"]) == (second["id"], second["term"], True)
    assert on.headers["etag"] == f'"{on.json()["version"]}"'
    assert (await tick(client, world, second)).status_code == 412  # another tab still has the old version
    after = (await shown(client, world))[1]
    assert [t["term"] for t in after] == PACK_WORDS  # a tick moves no word on the screen
    assert [t["term"] for t in after if t["ticked"]] == [second["term"]]
    audited = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and target = %s",
        (world["case"], f"focus_term:{second['id']}"),
    ).fetchone()
    assert audited == (1,)
    # confirming the issue brings its words in under the same ids, so a screen loaded before still works
    kept = await client.patch(url(world, f"focus/issues/{issue}"), json={"confirm": True}, headers={"if-match": '"1"'})
    assert kept.json()["terms"] == after
    assert (await tick(client, world, first)).json()["ticked"] is True
    assert (await client.post(url(world, "focus/confirm"))).json()["words"] == 2
    ticked = next(t for t in (await shown(client, world))[1] if t["id"] == second["id"])
    assert (await tick(client, world, ticked, ticked=False)).json()["ticked"] is False
    assert (await client.post(url(world, "focus/confirm"))).json()["words"] == 1


async def test_a_word_shown_on_an_untouched_letter_issue_is_only_the_named_experts_to_tick(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    add_focus_issue(admin, world["case"], number=1, text=WORDING)
    word = (await shown(await client_for(world["expert"]), world))[1][0]
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        assert (await tick(await client_for(world[person]), world, word)).status_code == status, person
    missing = {**word, "id": str(uuid.uuid4())}
    assert (await tick(await client_for(world["expert"]), world, missing)).status_code == 404
    assert admin.execute("select 1 from app.focus_terms where case_id = %s", (world["case"],)).fetchall() == []


async def test_a_version_says_whether_each_word_was_typed_or_ticked(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    assert {t["term"]: (t["origin"], t["chosen"]) for t in snapshot(admin, world)["terms"]} == {
        "fever": ("pack", "ticked"),
        "bowel symptoms": ("ai", "ticked"),
        "review letter": ("expert", "typed"),
    }


async def test_a_version_recorded_before_words_said_how_they_were_chosen_is_not_a_change(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.post(url(world, "focus/confirm"))
    old = snapshot(admin, world)
    for term in old["terms"]:
        term.pop("chosen", None)
    admin.execute("set session_replication_role = replica")  # append-only; only the test rewrites it
    admin.execute("update app.focus_versions set snapshot = %s where case_id = %s", (json.dumps(old), world["case"]))
    admin.execute("set session_replication_role = origin")
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is False
    again = (await client.post(url(world, "focus/confirm"))).json()
    assert (again["version"], again["changed"]) == (1, False)
    assert all("chosen" not in t for t in snapshot(admin, world)["terms"])  # nothing is claimed about them afterwards
