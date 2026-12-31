"""The period of a case's focus and the settings a confirmed version freezes (migration 9019; decision 0048).

`focus_settings.period_start` and `period_end` hold the period while it waits for the next confirm. Confirming copies
it into the version's snapshot with the pack versions, the rule set and the routes (`frozen_settings`), and
`version_settings` reads it back. A version with no period is read as the days either side of its index date that the
case's pack gives; bad values give no period, never an error.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest

from app.core import packs
from app.core.contracts import focus
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.packs import BOTH, FIXTURE, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

START, END = date(2021, 1, 5), date(2021, 6, 30)
INDEX = date(2021, 3, 4)
INSERT = "insert into app.focus_settings (case_id, period_start, period_end) values (%s, %s, %s)"


def window(combo: Combo) -> timedelta:
    return timedelta(days=int(combo.raw("specialty", "focus_topics.yaml")["always_show"]["days_around_index"]))


def snapshot(**extra: Any) -> dict[str, Any]:
    return {"issues": [], "terms": [], **extra}


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    expert, assistant, viewer, outsider = (seed.person() for _ in range(4))
    org = seed.org(kind="team", members={expert: "expert", assistant: "assistant", viewer: "expert"})
    seed.org(kind="personal", members={outsider: "owner"})
    case = seed.case(org, expert, status="active", members={assistant: "assistant", viewer: "viewer"})
    return {"expert": expert, "assistant": assistant, "viewer": viewer, "outsider": outsider, "case": case}


# --- the columns -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("start", "end"), [(START, END), (START, START), (None, None), (START, None), (None, END)])
def test_a_period_may_be_empty_half_given_or_one_day(
    admin: psycopg.Connection, world: dict[str, uuid.UUID], start: date | None, end: date | None
) -> None:
    admin.execute(INSERT, (world["case"], start, end))
    row = admin.execute(
        "select period_start, period_end from app.focus_settings where case_id = %s", (world["case"],)
    ).fetchone()
    assert row == (start, end)


def test_a_period_cannot_end_before_it_starts(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(INSERT, (world["case"], END, START))


async def test_the_named_expert_writes_the_period(api_db: Database, world: dict[str, uuid.UUID]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        await conn.execute(INSERT, (world["case"], START, START))
        await conn.execute("update app.focus_settings set period_end = %s where case_id = %s", (END, world["case"]))
        row = await (await conn.execute("select period_start, period_end from app.focus_settings")).fetchone()
    assert row == (START, END)


@pytest.mark.parametrize(("who", "sees"), [("assistant", 1), ("viewer", 1), ("outsider", 0)])
async def test_nobody_else_writes_the_period_and_an_outsider_does_not_see_it(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], who: str, sees: int
) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with api_db.request(scope_for(world[who])) as conn:
            await conn.execute(INSERT, (world["case"], START, END))
    admin.execute(INSERT, (world["case"], START, END))
    async with api_db.request(scope_for(world[who])) as conn:
        rows = await (await conn.execute("select period_start from app.focus_settings")).fetchall()
        changed = await conn.execute("update app.focus_settings set period_start = null")
    assert len(rows) == sees and changed.rowcount == 0


# --- what a version froze ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
async def test_a_version_gives_back_the_settings_it_froze(
    api_db: Database, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    pack = packs.default_library().combine(*combo.codes)
    frozen = focus.frozen_settings(pack, START, END, routes=("words", "rules"))
    add_focus_version(admin, case, 1, expert, snapshot(index_date=INDEX.isoformat(), **frozen))
    async with api_db.request(scope_for(expert)) as conn:
        got = await focus.version_settings(conn, case)
    assert got is not None
    assert got.period == focus.FocusPeriod(start=START, end=END, source="expert")
    assert got.pack_versions == pack.versions
    assert got.rule_set == focus.FOCUS_RULE_SET
    assert got.routes == ("words", "rules")


@pytest.mark.parametrize("on", [True, False])
async def test_a_version_says_which_meaning_search_it_froze(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], on: bool
) -> None:
    """The search of whole pages and the one of each entry are both the route `meaning`. The snapshot names the newer
    one only when it was on, so a version from before it existed still equals what a confirm would record."""
    pack = packs.default_library().combine(*FIXTURE.codes)
    frozen = focus.frozen_settings(pack, START, END, meaning_by_entry=on)
    assert ("meaning_by_entry" in frozen) is on
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(**frozen))
    async with api_db.request(scope_for(world["expert"])) as conn:
        got = await focus.version_settings(conn, world["case"])
    assert got is not None
    assert (got.meaning_by_entry, got.routes) == (on, focus.FIRST_ROUTES)


def test_settings_are_not_frozen_with_a_period_the_wrong_way_round_or_an_unknown_route() -> None:
    pack = packs.default_library().combine(*FIXTURE.codes)
    with pytest.raises(ValueError):
        focus.frozen_settings(pack, END, START)
    with pytest.raises(ValueError):
        focus.frozen_settings(pack, START, END, routes=("guess",))  # type: ignore[arg-type]


async def test_the_current_version_is_used_unless_one_is_named(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    first = {"period_start": "2020-01-01", "period_end": "2020-02-01"}
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(**first))
    second = {"period_start": START.isoformat(), "period_end": END.isoformat()}
    add_focus_version(admin, world["case"], 2, world["expert"], snapshot(**second))
    async with api_db.request(scope_for(world["expert"])) as conn:
        current = await focus.version_settings(conn, world["case"])
        named = await focus.version_settings(conn, world["case"], 1)
        missing = await focus.version_settings(conn, world["case"], 9)
    assert current is not None and current.period is not None and current.period.start == START
    assert named is not None and named.period is not None and named.period.start == date(2020, 1, 1)
    assert missing is None


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
async def test_an_old_version_falls_back_to_the_days_around_its_index_date(
    api_db: Database, admin: psycopg.Connection, seed: Seed, combo: Combo
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    add_focus_version(admin, case, 1, expert, snapshot(index_date=INDEX.isoformat()))
    async with api_db.request(scope_for(expert)) as conn:
        got = await focus.version_settings(conn, case)
    assert got is not None
    days = window(combo)
    assert got.period == focus.FocusPeriod(start=INDEX - days, end=INDEX + days, source="index_date")
    assert (got.rule_set, got.pack_versions, got.routes) == (1, None, focus.FIRST_ROUTES)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"period_start": START.isoformat()},
        {"period_start": None, "period_end": None},
        {"period_start": END.isoformat(), "period_end": START.isoformat()},
        {"period_start": "20210105", "period_end": END.isoformat()},
        {"period_start": 5, "period_end": ["2021-01-01"]},
    ],
)
async def test_a_period_that_cannot_be_read_is_never_used_and_never_an_error(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID], bad: dict[str, Any]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(**bad))
    add_focus_version(admin, world["case"], 2, world["expert"], snapshot(index_date=INDEX.isoformat(), **bad))
    async with api_db.request(scope_for(world["expert"])) as conn:
        without = await focus.version_settings(conn, world["case"], 1)
        with_index = await focus.version_settings(conn, world["case"], 2)
    assert without is not None and without.period is None
    assert with_index is not None and with_index.period is not None
    assert with_index.period.source == "index_date"


async def test_an_index_date_at_the_edge_of_the_calendar_gives_no_period(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date="0001-01-01"))
    async with api_db.request(scope_for(world["expert"])) as conn:
        got = await focus.version_settings(conn, world["case"])
    assert got is not None and got.period is None


async def test_no_version_or_no_access_gives_no_settings(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await focus.version_settings(conn, world["case"]) is None
    add_focus_version(admin, world["case"], 1, world["expert"], snapshot(index_date=INDEX.isoformat()))
    async with api_db.request(scope_for(world["outsider"])) as conn:
        assert await focus.version_settings(conn, world["case"]) is None
