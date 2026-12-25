"""Adding the words a spot check collected, from the reader's route to setup's new version (decisions 0039 and 0048).

The reader's own tests stand in for setup. Here nothing stands in: the app as it starts has setup's `add_focus_words`
registered, so the route no longer says "not available" and the words are in the next version. The route is told what
`GET /focus` showed (`seen`), and setup works it out again from the same packs.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the reader's tests)

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS
from app.core.packs import load_library
from app.features.setup import services
from tests.http.test_reader_focus_spot_check_routes import app, read_pages, url, world  # noqa: F401
from tests.http.test_setup_focus_confirm import give_period
from tests.support.focus import add_focus_issue
from tests.support.packs import FIXTURE, LAUNCH_ROOT

pytestmark = pytest.mark.anyio

TOPIC = FIXTURE.raw("specialty", "focus_topics.yaml")["topics"][0]
WORDING = f"Whether {TOPIC['triggers'][0]} was recognised in time"  # a wording the case's pack covers


async def finish_with_words(client: Any, admin: psycopg.Connection, w: dict[str, Any], *words: str) -> None:
    drawn = [e["id"] for e in (await client.post(url(w))).json()["entries"]]
    read_pages(admin, w, w["expert"], drawn)
    for entry in drawn:
        answered = await client.put(url(w, f"/answers/{entry}"), json={"answer": "relevant"})
        assert answered.status_code == 200 and answered.json()["offer_add_word"] is True
    for n, word in enumerate(words, start=1):
        kept = await client.post(url(w, "/add-word"), json={"term": word})
        assert kept.status_code == 200 and len(kept.json()["waiting_words"]) == n


async def apply(client: Any, w: dict[str, Any]) -> Any:
    """Use the words, having been shown the issues as they are now."""
    shown = (await client.get(f"/v1/cases/{w['case']}/focus")).json()["fingerprint"]
    return await client.post(url(w, "/apply-words"), json={"seen": shown})


async def test_the_words_of_a_finished_check_are_in_the_next_version(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    add_focus_issue(admin, world["case"], text=WORDING)  # the pack has words for it, so the packs are part of `seen`
    give_period(admin, world)
    client = await client_for(world["expert"])
    await finish_with_words(client, admin, world, "ferritin", "iron studies")
    done = await apply(client, world)
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}
    last = admin.execute(
        "select snapshot from app.focus_versions where case_id = %s and version = 2", (world["case"],)
    ).fetchone()
    assert last is not None and {"ferritin", "iron studies"} <= {t["term"] for t in last[0]["terms"]}
    sorts = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = %s", (world["case"], SCORE_FOCUS)
    ).fetchone()
    assert sorts == (1,)


async def test_what_the_screen_showed_is_compared_with_the_same_packs_it_was_shown_from(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """The packs setup's jobs were given are not the ones the screens read: they never decide what was shown."""
    add_focus_issue(admin, world["case"], text=WORDING)
    give_period(admin, world)
    client = await client_for(world["expert"])
    await finish_with_words(client, admin, world, "ferritin")
    others = load_library(LAUNCH_ROOT)  # not this case's packs
    services.configure(services.SetupServices(kit=None, ocr=None, storage=None, crypto=None, packs=others))
    try:
        done = await apply(client, world)
    finally:
        services.configure(None)
    assert done.status_code == 200 and done.json() == {"focus_version": 2, "waiting_words": []}


async def test_an_issue_added_after_the_screen_was_shown_keeps_the_words_waiting(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    add_focus_issue(admin, world["case"], text=WORDING)
    give_period(admin, world)
    client = await client_for(world["expert"])
    await finish_with_words(client, admin, world, "ferritin")
    shown = (await client.get(f"/v1/cases/{world['case']}/focus")).json()["fingerprint"]
    add_focus_issue(admin, world["case"], number=9, text="Whether the late issue was seen")
    refused = await client.post(url(world, "/apply-words"), json={"seen": shown})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "focus_changed"
    assert (await client.get(url(world))).json()["waiting_words"] == ["ferritin"]
    assert (await apply(client, world)).status_code == 200


async def test_with_no_period_the_words_go_on_waiting(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    add_focus_issue(admin, world["case"])
    client = await client_for(world["expert"])
    await finish_with_words(client, admin, world, "ferritin")
    refused = await apply(client, world)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"
    assert admin.execute("select 1 from app.focus_terms where case_id = %s", (world["case"],)).fetchone() is None
    give_period(admin, world)
    assert (await apply(client, world)).json() == {"focus_version": 2, "waiting_words": []}
