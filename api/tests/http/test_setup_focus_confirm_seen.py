"""Screen 06b: a confirm records only what the expert was shown (audit row FR-02, review of the fix).

`GET /focus` gives a `fingerprint` of what the screen shows: the issues, their words with each tick, and the dates.
`POST /focus/confirm` sends it back as `seen`. When anything of it is different by then (an issue the letter job added
late, or a change made in another tab), nothing is recorded: 409 `focus_changed`, and the screen shows the latest.

Each word of a version says how the expert chose it at the time (`chosen`), whoever suggested it first. Words we
unticked for the expert (migration 0384) are counted (`unticked_for_you`) until they confirm what they see.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.errors import ApiError
from app.core.packs import default_library
from tests.http.test_setup_focus_add_words import add
from tests.http.test_setup_focus_confirm import arrange, focus_on, give_period  # noqa: F401
from tests.http.test_setup_focus_terms import WORDING
from tests.http.test_setup_focus_words_seen import snapshot, tick
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]


async def seen(client: Any, world: World) -> dict[str, Any]:
    got = await client.get(url(world, "focus"))
    assert got.status_code == 200
    body: dict[str, Any] = got.json()
    return body


async def confirm(client: Any, world: World, fingerprint: str) -> Any:
    return await client.post(url(world, "focus/confirm"), json={"seen": fingerprint, "without_words": True})


def versions(admin: psycopg.Connection, world: World) -> int:
    row = admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert row is not None
    return int(row[0])


async def test_an_issue_the_letter_job_adds_after_the_screen_loaded_is_not_confirmed_unseen(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    before = await seen(client, world)
    late = add_focus_issue(admin, world["case"], number=9, text="Whether the late issue was seen")
    refused = await confirm(client, world, before["fingerprint"])
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    assert versions(admin, world) == 0
    status = admin.execute("select status from app.focus_issues where id = %s", (late,)).fetchone()
    assert status == ("suggested",)
    # shown the latest, the expert can confirm it
    done = await confirm(client, world, (await seen(client, world))["fingerprint"])
    assert done.status_code == 200 and versions(admin, world) == 1


@pytest.mark.parametrize("change", ["period", "event", "tick", "untick", "type", "reword", "remove", "add", "suggest"])
async def test_a_change_made_in_another_tab_is_not_confirmed_unseen(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, change: str
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    before = await seen(client, world)
    words = {t["term"]: t for i in before["issues"] for t in i["terms"]}
    issue, first = f"focus/issues/{ids['letter']}", {"if-match": f'"{before["issues"][0]["version"]}"'}
    if change == "period":
        other = await client.put(url(world, "focus/period"), json={"start": "2020-01-01", "end": "2020-12-31"})
    elif change == "event":
        other = await client.put(url(world, "focus/index-date"), json={"index_date": "2020-02-01"})
    elif change == "tick":
        other = await tick(client, world, words["shivering"])
    elif change == "untick":
        other = await tick(client, world, words["fever"], ticked=False)
    elif change == "type":
        other = await client.post(url(world, f"{issue}/terms"), json={"term": "typed elsewhere"})
    elif change == "reword":
        other = await client.patch(url(world, issue), json={"text": "Worded in another tab"}, headers=first)
    elif change == "remove":
        other = await client.patch(url(world, issue), json={"remove": True}, headers=first)
    elif change == "add":
        other = await client.post(url(world, "focus/issues"), json={"text": "Whether another was added"})
    else:
        add_focus_term(admin, world["case"], ids["letter"], "offered elsewhere", origin="ai", status="suggested")
        other = None
    assert other is None or other.status_code in (200, 201)
    refused = await confirm(client, world, before["fingerprint"])
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    assert versions(admin, world) == 0


@pytest.mark.parametrize("change", ["packs", "search", "meaning"])
async def test_a_release_or_a_new_search_since_the_screen_loaded_is_not_confirmed_unseen(
    client_for: ClientFor,
    world: World,
    focus_on: None,
    admin: psycopg.Connection,
    api_db: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """The packs decide what is always read in full, and a version freezes them with the searches: when they move, the
    count the expert was shown may be wrong and they were not told the lists were updated. Refused, they see both."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    before = (await seen(client, world))["fingerprint"]
    if change == "packs":  # a release that changes nothing on the screen but what is always read in full
        codes = admin.execute(
            "select jurisdiction, case_type, specialty from app.cases where id = %s", (world["case"],)
        ).fetchone()
        assert codes is not None
        pack = default_library().combine(*codes)
        monkeypatch.setattr(pack, "versions", {k: f"{v}.later" for k, v in pack.versions.items()})
    else:
        flag = "focus_rules" if change == "search" else "focus_meaning"
        Seed(admin).flag(flag, "person", world["expert"])
    refused = await confirm(client, world, before)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    with pytest.raises(ApiError) as words:
        await add(client, api_db, world, "ferritin", seen=before)
    assert words.value.code == "focus_changed" and versions(admin, world) == 0
    latest = (await seen(client, world))["fingerprint"]
    assert (await confirm(client, world, latest)).status_code == 200


async def test_what_the_screen_shows_is_confirmed_and_a_second_tap_changes_nothing(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    """Confirming changes what is stored (an issue is confirmed) but nothing the expert reads, so the same
    fingerprint still holds; so does accepting an issue, which stores the words already on the screen."""
    arrange(admin, world)
    untouched = add_focus_issue(admin, world["case"], number=4, text=WORDING)
    client = await client_for(world["expert"])
    before = await seen(client, world)
    kept = await client.patch(
        url(world, f"focus/issues/{untouched}"), json={"confirm": True}, headers={"if-match": '"1"'}
    )
    assert kept.status_code == 200
    first = await confirm(client, world, before["fingerprint"])
    assert first.status_code == 200 and first.json()["changed"] is True
    again = await confirm(client, world, before["fingerprint"])
    assert again.status_code == 200 and again.json()["changed"] is False
    assert (await seen(client, world))["fingerprint"] == before["fingerprint"]


@pytest.mark.parametrize(
    "body", [None, {"seen": "not a fingerprint"}, {"seen": None}, {}, {"seen": "0" * 64, "more": 1}]
)
async def test_a_confirm_that_does_not_say_what_was_seen_is_refused(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, body: dict[str, Any] | None
) -> None:
    """R10-17: what the expert was shown is part of every confirm; one with no body at all is refused as well."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    assert (await client.post(url(world, "focus/confirm"), json=body)).status_code == 422
    assert versions(admin, world) == 0


async def test_a_version_keeps_how_each_word_was_chosen_when_it_was_chosen(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    """A word the pack or the model offered and the expert typed is `typed`; one they ticked is `ticked`; a word of
    their own that they unticked and ticked again is still the one they typed."""
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    terms = url(world, f"focus/issues/{ids['letter']}/terms")
    for word in ("shivering", "colonoscopy"):  # offered by the pack and by the model, never ticked
        assert (await client.post(terms, json={"term": word})).status_code == 201
    words = {t["term"]: t for i in (await seen(client, world))["issues"] for t in i["terms"]}
    assert (await tick(client, world, words["rigors"])).status_code == 200
    off = (await tick(client, world, words["review letter"], ticked=False)).json()
    assert (await tick(client, world, off)).status_code == 200
    assert (await confirm(client, world, (await seen(client, world))["fingerprint"])).status_code == 200
    assert {t["term"]: (t["origin"], t["chosen"]) for t in snapshot(admin, world)["terms"]} == {
        "fever": ("pack", "ticked"),
        "bowel symptoms": ("ai", "ticked"),
        "shivering": ("pack", "typed"),
        "colonoscopy": ("ai", "typed"),
        "rigors": ("pack", "ticked"),
        "review letter": ("expert", "typed"),
    }
    # typed in a spot check, after being unticked
    words = {t["term"]: t for i in (await seen(client, world))["issues"] for t in i["terms"]}
    assert (await tick(client, world, words["rigors"], ticked=False)).status_code == 200
    await add(client, api_db, world, "rigors")
    chosen = {(t["issue_id"], t["term"]): t["chosen"] for t in snapshot(admin, world)["terms"]}
    assert chosen[(str(ids["letter"]), "rigors")] == "typed"


async def test_words_we_unticked_are_counted_until_the_expert_confirms_what_they_see(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    assert (await seen(client, world))["unticked_for_you"] == 0
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where id = any(%s)",
        ([ids["pack"], ids["removed_issue_word"]],),  # the second sits on an issue the expert took out
    )
    now = await seen(client, world)
    assert now["unticked_for_you"] == 1
    assert (await confirm(client, world, now["fingerprint"])).status_code == 200
    assert (await seen(client, world))["unticked_for_you"] == 0


async def test_a_word_we_unticked_and_the_expert_ticked_again_is_no_longer_counted(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where id = %s", (ids["pack"],)
    )
    now = await seen(client, world)
    assert now["unticked_for_you"] == 1
    word = next(t for i in now["issues"] for t in i["terms"] if t["id"] == str(ids["pack"]))
    assert (await tick(client, world, word, ticked=True)).status_code == 200
    assert (await seen(client, world))["unticked_for_you"] == 0  # nothing is unticked for them any more
