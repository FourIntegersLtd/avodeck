"""Screen 06b: the period the expert reads in full (decision 0048: a must-read core).

`PUT /focus/period` sets the first and last day, both included and both needed (named expert only,
`question.confirm`, flag `focus_filter`, CSRF, audited with ids only); `GET /focus` shows it. A period that ends
before it starts, reaches past today or is not two dates is refused with 422 and changes nothing. Like a word, it
takes effect only in the next version: `POST /focus/confirm` freezes the period with the pack versions, the rule set
and the routes, as `version_settings` reads them, and the focus says `pending_changes` while the saved period differs
from the last version's. A pack that has since moved on waits to be confirmed too, because it decides what is always
read in full (FR-17): `packs_updated` says so, and `pending_changes` is then false (R10-16). Only a confirm makes the
new version, never a look. The date of the event stays as it was, beside the period. No date is ever logged or echoed back.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import FIRST_ROUTES, FOCUS_RULE_SET, FocusPeriod, version_settings
from tests.http.test_setup_focus_confirm import arrange, focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for
from tests.support.focus import add_focus_issue, add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

PATH = "focus/period"


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


PERIOD = {"start": ago(400), "end": ago(40)}
LONGER = {"start": ago(500), "end": ago(40)}


def snapshots(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[dict[str, Any]]:
    rows = admin.execute(
        "select snapshot from app.focus_versions where case_id = %s order by version", (world["case"],)
    ).fetchall()
    return [r[0] for r in rows]


# --- setting and showing it -------------------------------------------------------------------------------------


async def test_the_period_is_set_shown_and_changed(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])  # no step-up: this is not a risky action
    assert (await client.get(url(world, "focus"))).json()["period"] is None
    for wanted in (PERIOD, LONGER):
        done = await client.put(url(world, PATH), json=wanted)
        assert done.status_code == 200 and done.json() == wanted
        assert (await client.get(url(world, "focus"))).json()["period"] == wanted


async def test_a_period_of_one_day_and_one_that_ends_today_are_taken(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    for start, end in ((ago(40), ago(40)), (ago(40), ago(0))):
        assert (await client.put(url(world, PATH), json={"start": start, "end": end})).status_code == 200


async def test_the_period_and_the_date_of_the_event_do_not_disturb_each_other(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    await client.put(url(world, "focus/index-date"), json={"index_date": ago(60)})
    assert (await client.put(url(world, PATH), json=PERIOD)).status_code == 200
    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["index_date"], shown["period"]) == (ago(60), PERIOD)
    await client.put(url(world, "focus/index-date"), json={"index_date": None})
    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["index_date"], shown["period"]) == (None, PERIOD)


BAD: list[dict[str, Any]] = [
    {"start": ago(40), "end": ago(41)},  # ends before it starts
    {"start": ago(40), "end": ago(-3)},  # reaches past today
    {"start": ago(-3), "end": ago(-5)},
    {"start": ago(40)},  # both days are needed
    {"end": ago(40)},
    {"start": None, "end": ago(40)},
    {"start": ago(40), "end": None},
    {},
    {"start": "2025-02-30", "end": ago(40)},
    {"start": "01/02/2025", "end": ago(40)},
    {"start": "last spring", "end": ago(40)},
    {"start": 20250101, "end": ago(40)},
    {**PERIOD, "extra": "x"},
]


@pytest.mark.parametrize("bad", BAD, ids=range(len(BAD)))
async def test_a_period_that_cannot_be_used_is_refused_and_not_echoed(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, bad: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.put(url(world, PATH), json=LONGER)).status_code == 200
    refused = await client.put(url(world, PATH), json=bad)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "invalid"
    assert not [v for v in bad.values() if isinstance(v, str) and len(v) > 1 and v in refused.text]
    assert (await client.get(url(world, "focus"))).json()["period"] == LONGER  # nothing was changed


# --- who may ----------------------------------------------------------------------------------------------------


async def test_only_the_named_expert_sets_it_and_others_on_the_case_see_it(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, seed: Any
) -> None:
    expert = await client_for(world["expert"])
    assert (await expert.put(url(world, PATH), json=PERIOD)).status_code == 200
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        seed.flag("focus_filter", "person", world[person])
        refused = await (await client_for(world[person])).put(url(world, PATH), json=LONGER)
        assert refused.status_code == status, person
    for person in ("assistant", "viewer"):
        shown = await (await client_for(world[person])).get(url(world, "focus"))
        assert shown.json()["period"] == PERIOD, person


async def test_it_needs_the_csrf_token(client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None) -> None:
    refused = await (await client_for(world["expert"], csrf=False)).put(url(world, PATH), json=PERIOD)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "csrf_required"
    shown = await (await client_for(world["expert"])).get(url(world, "focus"))
    assert shown.json()["period"] is None


async def test_with_the_flag_off_there_is_no_route(
    client_for: ClientFor, world: dict[str, uuid.UUID], admin: psycopg.Connection, seed: Any
) -> None:
    client = await client_for(world["expert"])  # the flag is not on
    assert (await client.put(url(world, PATH), json=PERIOD)).status_code == 404
    assert admin.execute("select 1 from app.focus_settings where case_id = %s", (world["case"],)).fetchone() is None
    seed.flag("focus_filter", "person", world["expert"])
    assert (await client.put(url(world, PATH), json=PERIOD)).status_code == 200  # the flag was the only thing missing


async def test_a_change_is_audited_with_ids_only_and_no_date_is_logged(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    focus_on: None,
    admin: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    await client.put(url(world, PATH), json={"start": ago(40), "end": ago(41)})  # refused: nothing to record
    rows = admin.execute(
        "select target from app.audit_log where case_id = %s and action = 'focus.period_changed'", (world["case"],)
    ).fetchall()
    assert rows == [(f"focus_settings:{world['case']}",)]
    printed = "\n".join(r.getMessage() for r in caplog.records)
    assert not [d for d in (*PERIOD.values(), ago(41)) if d in printed]


# --- confirming ---------------------------------------------------------------------------------------------------


async def test_confirming_freezes_the_period_the_packs_the_rule_set_and_the_routes(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 1
    async with api_db.request(scope_for(world["expert"])) as conn:
        frozen = await version_settings(conn, world["case"])
    assert frozen is not None
    assert frozen.period == FocusPeriod(
        start=date.fromisoformat(PERIOD["start"]), end=date.fromisoformat(PERIOD["end"]), source="expert"
    )
    assert frozen.pack_versions  # every layer of the case's packs, with its version
    assert (frozen.rule_set, frozen.routes) == (FOCUS_RULE_SET, FIRST_ROUTES)


async def test_confirming_freezes_a_new_search_only_when_its_flag_is_on(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    """Switching a search on waits for the expert's next confirm; the version made before keeps the searches it had."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 1
    seed = Seed(admin)
    seed.flag("focus_rules", "person", world["expert"])
    seed.flag("focus_meaning", "person", world["expert"])
    now = (await client.get(url(world, "focus"))).json()
    assert (now["pending_changes"], now["packs_updated"]) == (False, True)  # not the expert's own change (R10-16)
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 2
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False
    async with api_db.request(scope_for(world["expert"])) as conn:
        first, second = [await version_settings(conn, world["case"], n) for n in (1, 2)]
    assert first is not None and second is not None
    assert (first.routes, first.meaning_by_entry) == (FIRST_ROUTES, False)
    assert (second.routes, second.meaning_by_entry) == (("words", "meaning", "rules"), True)


async def test_a_changed_period_is_pending_until_confirmed_and_the_earlier_version_keeps_its_own(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])

    async def pending() -> bool:
        return bool((await client.get(url(world, "focus"))).json()["pending_changes"])

    await client.put(url(world, PATH), json=PERIOD)
    assert await pending() is True
    await client.post(url(world, "focus/confirm"))
    assert await pending() is False
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False

    await client.put(url(world, PATH), json=LONGER)
    assert await pending() is True
    await client.put(url(world, PATH), json=PERIOD)  # put back before confirming
    assert await pending() is False

    await client.put(url(world, PATH), json=LONGER)
    done = (await client.post(url(world, "focus/confirm"))).json()
    assert (done["version"], done["changed"]) == (2, True)
    assert await pending() is False
    assert [(s["period_start"], s["period_end"]) for s in snapshots(admin, world)] == [
        (PERIOD["start"], PERIOD["end"]),
        (LONGER["start"], LONGER["end"]),
    ]


async def test_a_pack_that_has_moved_on_waits_to_be_confirmed_and_only_a_confirm_makes_the_new_version(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    await client.post(url(world, "focus/confirm"))
    stored = snapshots(admin, world)[0]
    older_pack = {**stored, "pack_versions": {k: "earlier@0" for k in stored["pack_versions"]}}
    add_focus_version(admin, world["case"], 2, world["expert"], older_pack)

    async def waiting() -> tuple[bool, bool]:
        now = (await client.get(url(world, "focus"))).json()
        return now["pending_changes"], now["packs_updated"]

    assert await waiting() == (False, True)  # the expert changed nothing: only the lists did (R10-16)
    assert len(snapshots(admin, world)) == 2  # looking makes no version
    await client.put(url(world, PATH), json=LONGER)
    assert await waiting() == (True, False)  # the expert's own change is the reason to give
    await client.put(url(world, PATH), json=PERIOD)
    admin.execute("delete from app.jobs where case_id = %s", (world["case"],))
    done = (await client.post(url(world, "focus/confirm"))).json()
    # the same issues, words and dates: the group to read in full is still worked out again, under today's packs
    assert (done["version"], done["changed"], done["scoring_queued"]) == (3, True, True)
    assert snapshots(admin, world)[1:] == [older_pack, stored]  # what the earlier one froze stays
    assert await waiting() == (False, False)
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False


async def test_a_word_the_packs_moved_to_another_topic_is_not_the_experts_change(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """R10-16: a release that moves a ticked word to another topic changes the version's topic for it, never what the
    expert did. It still waits for a confirm, which sorts under the new topic."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    await client.post(url(world, "focus/confirm"))
    stored = snapshots(admin, world)[0]
    assert any(t["pack_topic_key"] for t in stored["terms"])
    moved = {
        **stored,
        "pack_versions": {k: "earlier@0" for k in stored["pack_versions"]},
        "terms": [{**t, "pack_topic_key": t["pack_topic_key"] and "earlier_topic"} for t in stored["terms"]],
    }
    add_focus_version(admin, world["case"], 2, world["expert"], moved)
    now = (await client.get(url(world, "focus"))).json()
    assert (now["pending_changes"], now["packs_updated"]) == (False, True)
    done = (await client.post(url(world, "focus/confirm"))).json()
    assert (done["version"], done["changed"]) == (3, True)
    assert snapshots(admin, world)[2] == stored


async def test_a_version_from_before_pack_versions_were_kept_is_not_a_change_by_itself(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    await client.post(url(world, "focus/confirm"))
    without = {**snapshots(admin, world)[0], "pack_versions": None}
    add_focus_version(admin, world["case"], 2, world["expert"], without)
    now = (await client.get(url(world, "focus"))).json()
    assert (now["pending_changes"], now["packs_updated"]) == (False, False)
    assert (await client.post(url(world, "focus/confirm"))).json()["changed"] is False


async def test_new_sorting_rules_wait_as_ours_and_confirm_as_a_new_version(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, PATH), json=PERIOD)
    await client.post(url(world, "focus/confirm"))
    older = {**snapshots(admin, world)[0], "rule_set": FOCUS_RULE_SET - 1}
    add_focus_version(admin, world["case"], 2, world["expert"], older)
    now = (await client.get(url(world, "focus"))).json()
    assert (now["pending_changes"], now["packs_updated"]) == (False, True)
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 3


async def test_a_case_confirmed_with_only_the_date_of_the_event_keeps_working(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    """The version from before the period existed is read as the pack's days around the date, is not pending by
    itself, and gives way to the expert's own period at the next confirm."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    await client.put(url(world, "focus/index-date"), json={"index_date": ago(60)})
    await client.put(url(world, PATH), json=PERIOD)
    await client.post(url(world, "focus/confirm"))
    old = {k: v for k, v in snapshots(admin, world)[0].items() if k in ("issues", "terms", "index_date")}
    add_focus_version(admin, world["case"], 2, world["expert"], old)
    admin.execute(
        "update app.focus_settings set period_start = null, period_end = null where case_id = %s", (world["case"],)
    )
    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["period"], shown["pending_changes"], shown["version"]) == (None, False, 2)
    async with api_db.request(scope_for(world["expert"])) as conn:
        before = await version_settings(conn, world["case"])
    assert before is not None and before.rule_set == 1
    assert before.period is not None and before.period.source == "index_date"

    await client.put(url(world, PATH), json=PERIOD)
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is True
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 3
    async with api_db.request(scope_for(world["expert"])) as conn:
        after = await version_settings(conn, world["case"])
    assert after is not None and after.period is not None and after.period.source == "expert"


# --- a new confirm needs a period -------------------------------------------------------------------------------


async def test_a_confirm_without_a_period_is_refused_and_records_nothing(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """The date of the event does not stand in for the period: the expert says which days they will read in full."""
    client = await client_for(world["expert"])
    nothing = await client.post(url(world, "focus/confirm"))  # no issue and no period: the issue is asked for first
    assert nothing.status_code == 409 and nothing.json()["error"]["code"] == "no_issues"
    issue = add_focus_issue(admin, world["case"])
    for date_too in (False, True):
        if date_too:
            await client.put(url(world, "focus/index-date"), json={"index_date": ago(60)})
        refused = await client.post(url(world, "focus/confirm"))
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"
    assert snapshots(admin, world) == []
    assert admin.execute("select status from app.focus_issues where id = %s", (issue,)).fetchone() == ("suggested",)
    assert admin.execute("select 1 from app.jobs where case_id = %s", (world["case"],)).fetchone() is None

    await client.put(url(world, PATH), json=PERIOD)
    assert (await client.post(url(world, "focus/confirm"))).json()["version"] == 1


async def test_a_version_confirmed_with_only_the_date_is_still_read_but_not_confirmed_again_without_a_period(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    add_focus_issue(admin, world["case"])
    old: dict[str, object] = {"issues": [], "terms": [], "index_date": ago(60)}
    add_focus_version(admin, world["case"], 1, world["expert"], old)
    client = await client_for(world["expert"])
    refused = await client.post(url(world, "focus/confirm"))
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"
    assert snapshots(admin, world) == [old]
    async with api_db.request(scope_for(world["expert"])) as conn:
        read = await version_settings(conn, world["case"])
    assert read is not None and read.period is not None and read.period.source == "index_date"
