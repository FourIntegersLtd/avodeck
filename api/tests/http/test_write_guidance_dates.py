"""WRONG-014: the guidance beside an opinion is that of the time the question is about, and the screen says which.

The period confirmed for the case comes first, then the dates in the question's own wording; the date of one entry
is used only when there is neither, and the answer says so (`guidance_dates`). `guidance_on` stays.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from app.core.db import Database
from app.core.packs import default_library
from app.features.write.ports import Guidance
from app.features.write.services import WriteServices, configure
from tests.fixtures.write.world import Reads, World, app_for, build, of_the_packs_kind
from tests.support.db import ClientFor
from tests.support.packs import BOTH, FIXTURE, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

FACT_DAY = date(2024, 5, 15)


def _version(label: str, start: date, end: date | None) -> Guidance:
    return Guidance(source="zz_body", code="ZZ1", title="Made-up guidance", version_label=label, in_force_from=start,
                    in_force_to=end, url=None)  # fmt: skip


OLD, NEW = _version("old", date(2015, 1, 1), date(2020, 1, 1)), _version("new", date(2020, 1, 1), None)


class Guidebook:
    async def in_force(self, conn: Any, case_id: uuid.UUID, pack: Any, start: date, end: date) -> list[Guidance]:
        return [g for g in (OLD, NEW) if g.in_force_from <= end and (g.in_force_to is None or start < g.in_force_to)]


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads) -> Iterator[FastAPI]:
    made = app_for(api_db, auth_env, combo, reads)
    configure(WriteServices(crypto=made.state.crypto, reads=reads, guidance=Guidebook()))
    yield made
    configure(None)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    w = of_the_packs_kind(admin, build(seed, admin, combo, reads), combo)
    admin.execute("update app.facts set event_date = %s where id = %s", (FACT_DAY, w.verified))
    return w


def ask(admin: psycopg.Connection, w: World, words: str) -> None:
    admin.execute("update app.questions set confirmed_text = %s where id = %s", (words, w.question))


def confirm_focus(seed: Seed, w: World, **snapshot: str) -> None:
    seed.flag("focus_filter", "person", w.expert)
    seed.admin.execute(  # the case's row is written with the case (migration 0092), so this sets it
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (w.case, w.expert),
    )
    seed.admin.execute(
        "insert into app.focus_versions (case_id, version, confirmed_by, snapshot) values (%s, 1, %s, %s)",
        (w.case, w.expert, Jsonb(snapshot)),
    )


async def shown(client_for: ClientFor, w: World, query: str = "") -> tuple[Any, list[Any], list[str]]:
    resp = await (await client_for(w.expert)).get(w.url(f"questions/{w.question}/workspace{query}"))
    assert resp.status_code == 200, resp.text
    got = resp.json()
    spans = [(d["start"], d["end"], d["source"]) for d in got["guidance_dates"]]
    return got["guidance_on"], spans, [g["version_label"] for g in got["guidance"]]


async def test_with_no_period_and_no_date_in_the_question_it_says_the_date_is_one_entrys(
    client_for: ClientFor, world: World
) -> None:
    assert await shown(client_for, world) == ("2024-05-15", [("2024-05-15", "2024-05-15", "entry")], ["new"])


async def test_the_dates_in_the_question_come_before_an_entrys(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    ask(admin, world, "Was care between March 2018 and 3 June 2021 reasonable?")
    span = ("2018-03-01", "2021-06-03", "question")
    assert await shown(client_for, world) == ("2018-03-01", [span], ["old", "new"])


async def test_figures_in_the_question_are_read_in_the_packs_order(
    client_for: ClientFor, world: World, admin: psycopg.Connection, combo: Combo
) -> None:
    ask(admin, world, "Was care on 04/05/2018 reasonable?")
    day = "2018-04-05" if combo is FIXTURE else "2018-05-04"
    assert await shown(client_for, world) == (day, [(day, day, "question")], ["old"])


async def test_the_period_the_expert_confirmed_comes_before_the_question_s_wording(
    client_for: ClientFor, world: World, admin: psycopg.Connection, seed: Seed
) -> None:
    confirm_focus(seed, world, period_start="2017-01-01", period_end="2018-12-31")
    admin.execute(
        "update app.cases set period_start = '2010-01-01', period_end = '2024-12-31' where id = %s", (world.case,)
    )
    ask(admin, world, "Was care on 3 June 2018 reasonable?")
    spans = [("2017-01-01", "2018-12-31", "period"), ("2018-06-03", "2018-06-03", "question")]
    assert await shown(client_for, world) == ("2017-01-01", spans, ["old"])


async def test_a_date_in_the_question_outside_the_confirmed_period_is_shown_as_well(
    client_for: ClientFor, world: World, admin: psycopg.Connection, seed: Seed
) -> None:
    confirm_focus(seed, world, period_start="2017-01-01", period_end="2018-12-31")
    ask(admin, world, "Was care on 3 June 2021 reasonable?")
    spans = [("2017-01-01", "2018-12-31", "period"), ("2021-06-03", "2021-06-03", "question")]
    assert await shown(client_for, world) == ("2017-01-01", spans, ["old", "new"])


async def test_the_case_s_own_period_of_care_is_used_when_no_period_is_confirmed_for_the_issues(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    admin.execute(
        "update app.cases set period_start = '2017-01-01', period_end = '2018-12-31' where id = %s", (world.case,)
    )
    span = ("2017-01-01", "2018-12-31", "case")
    assert await shown(client_for, world) == ("2017-01-01", [span], ["old"])


async def test_the_date_of_the_event_comes_before_one_entrys_but_after_the_question_s_wording(
    client_for: ClientFor, world: World, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    """A version confirmed with only the date of the event stands for the pack's days either side of it."""
    confirm_focus(seed, world, index_date="2018-06-15")
    days = int(default_library().combine(*combo.codes).focus_always_show()["days_around_index"])
    assert days > 0
    start, end = (str(date(2018, 6, 15) + timedelta(days=n)) for n in (-days, days))
    assert (await shown(client_for, world))[1] == [(start, end, "event")]
    ask(admin, world, "Was care on 3 June 2021 reasonable?")
    assert (await shown(client_for, world))[1] == [("2021-06-03", "2021-06-03", "question")]


async def test_a_period_is_not_used_while_focused_review_is_off(
    client_for: ClientFor, world: World, admin: psycopg.Connection, seed: Seed
) -> None:
    confirm_focus(seed, world, period_start="2017-01-01", period_end="2018-12-31")
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world.case,))
    assert (await shown(client_for, world))[1] == [("2024-05-15", "2024-05-15", "entry")]


async def test_a_day_asked_for_is_the_only_one_used(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    ask(admin, world, "Was care on 3 June 2021 reasonable?")
    assert await shown(client_for, world, "?on=2018-03-01") == (
        "2018-03-01", [("2018-03-01", "2018-03-01", "asked")], ["old"],
    )  # fmt: skip


async def test_with_no_date_anywhere_there_is_none(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    admin.execute("update app.facts set event_date = null where case_id = %s", (world.case,))
    assert await shown(client_for, world) == (None, [], [])


async def test_everyone_who_sees_the_question_gets_the_same_dates(
    client_for: ClientFor, world: World, admin: psycopg.Connection
) -> None:
    ask(admin, world, "The patient, whose date of birth is 1 February 1950, was seen on 3 June 2018.")
    for person in (world.expert, world.assistant, world.viewer):
        got = (await (await client_for(person)).get(world.url(f"questions/{world.question}/workspace"))).json()
        assert got["guidance_dates"] == [{"start": "2018-06-03", "end": "2018-06-03", "source": "question"}]
