"""Screen 06b: how many entries the expert must read in full, shown before they confirm the dates (FR-17).

`GET /focus/core-count?start=&end=` counts what `core_preview` counts and says whether every entry has been found yet.
It saves nothing. It counts entries by date, so it needs access to the content of the records: an organisation owner or
admin with no role on the case is refused (403, as for anything on a case they see but may not do), and an outsider
gets 404. The days it refuses are the days `PUT /focus/period` refuses, and it never repeats them.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from datetime import date, timedelta

import psycopg
import pytest

from app.core.packs import default_library
from tests.http.test_setup_focus_confirm import focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import ClientFor
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

PATH = "focus/core-count"
TODAY = date.today()
START, END = TODAY - timedelta(days=400), TODAY - timedelta(days=40)
DATES = {"start": START.isoformat(), "end": END.isoformat()}
OUTSIDE = START - timedelta(days=100)


def add_records(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> uuid.UUID:
    """Six entries on two pages: two in the dates, one with no date, one of an always-read kind, one from an
    always-read source, and one that is none of these. Returns the first page."""
    case, seed = world["case"], Seed(admin)
    always = default_library().combine(*LAUNCH.codes).focus_always_show()
    document = seed.document(case)
    plain, sourced = seed.page(case, document, 1), seed.page(case, document, 2)
    admin.execute("update app.pages set source_type = %s where id = %s", (sorted(always["source_types"])[0], sourced))
    add_entry(admin, case, plain, 1, kind="consultation", event_date=START)
    add_entry(admin, case, plain, 2, kind="consultation", event_date=END)
    add_entry(admin, case, plain, 3, kind="consultation")
    add_entry(admin, case, plain, 4, kind=sorted(always["entry_kinds"])[0], event_date=OUTSIDE)
    add_entry(admin, case, plain, 5, kind="consultation", event_date=OUTSIDE)
    add_entry(admin, case, sourced, 1, kind="consultation", event_date=OUTSIDE)
    for page in (plain, sourced):
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, stage, extracted_at, entries_extracted_at)"
            " values (%s, (select bundle_id from app.cases where id = %s), 'done', now(), now())",
            (page, case),
        )
    return plain


async def test_the_entries_to_read_in_full_are_counted_with_why_and_nothing_is_saved(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    add_records(admin, world)
    client = await client_for(world["expert"])
    got = await client.get(url(world, PATH), params=DATES)
    assert got.status_code == 200
    counted = {"total": 5, "period": 2, "undated": 1, "kind": 1, "source": 1, "all_found": True}
    assert counted.items() <= got.json().items()

    shorter = {**DATES, "end": (END - timedelta(days=1)).isoformat()}  # both days are included, so one entry leaves
    less = (await client.get(url(world, PATH), params=shorter)).json()
    assert (less["total"], less["period"]) == (4, 1)
    assert (await client.get(url(world, "focus"))).json()["period"] is None


async def test_it_says_when_some_entries_are_still_to_be_found(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    page = add_records(admin, world)
    admin.execute("update app.page_analysis set entries_extracted_at = null where page_id = %s", (page,))
    client = await client_for(world["expert"])
    got = (await client.get(url(world, PATH), params=DATES)).json()
    assert (got["total"], got["all_found"]) == (5, False)


@pytest.mark.parametrize(
    "asked",
    [
        {"start": DATES["end"], "end": DATES["start"]},
        {"start": DATES["start"], "end": (TODAY + timedelta(days=3)).isoformat()},
        {"start": DATES["start"]},
        {"end": DATES["end"]},
        {},
        {"start": "2025-02-30", "end": DATES["end"]},
        {"start": "20250101", "end": DATES["end"]},
        {"start": "last spring", "end": DATES["end"]},
        {**DATES, "until": DATES["end"]},
    ],
    ids=["reversed", "future", "no end", "no start", "neither", "no such day", "not ISO", "words", "unknown name"],
)
async def test_days_that_cannot_be_used_are_refused_and_not_repeated(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, asked: dict[str, str]
) -> None:
    client = await client_for(world["expert"])
    refused = await client.get(url(world, PATH), params=asked)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"
    assert not [day for day in asked.values() if day in refused.text]


async def test_only_people_who_may_see_the_records_get_a_count(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """An owner or admin of the organisation may see that the case exists, not how its records are dated."""
    seed = Seed(admin)
    row = admin.execute("select organisation_id from app.cases where id = %s", (world["case"],)).fetchone()
    assert row is not None
    people = {who: world[who] for who in ("assistant", "viewer", "outsider")}
    for role in ("owner", "admin"):
        people[role] = seed.person()
        seed.membership(row[0], people[role], role)
    answers = {}
    for who, person in people.items():
        seed.flag("focus_filter", "person", person)
        answers[who] = (await (await client_for(person)).get(url(world, PATH), params=DATES)).status_code
    assert answers == {"assistant": 200, "viewer": 200, "outsider": 404, "owner": 403, "admin": 403}


async def test_with_focused_review_off_there_is_no_count(client_for: ClientFor, world: dict[str, uuid.UUID]) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(url(world, PATH), params=DATES)).status_code == 404
