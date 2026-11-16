"""The two reads slice F's review-scope appendix and final check need from `core/contracts/focus.py` (decision 0039):

- `focus_issues(conn, case_id, version=None)`: the issues the expert confirmed in a version, in number order.
- `spot_check_outcome(conn, case_id)`: whether the current version's spot check is done, how many entries were
  drawn and how many were marked relevant and not relevant. "Not done" (nothing drawn) when the case has no
  confirmed version, when no sample was drawn, and when the sample's table does not exist yet (slice B builds it).
Runs on the caller's connection under row-level security.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from app.core.contracts.focus import SpotCheckOutcome, focus_issues, spot_check_outcome
from app.core.db import Database
from tests.fixtures.report.focus import confirm_focus, draw_sample, make_stand_in, remove_stand_in, table_exists
from tests.support.db import scope_for
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NOT_DONE = SpotCheckOutcome(done=False, drawn=0, relevant=0, not_relevant=0)


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    p = {n: seed.person() for n in ("expert", "outsider")}
    org = seed.org(kind="team", members={p["expert"]: "owner"})
    seed.org(kind="personal", members={p["outsider"]: "owner"})
    p["case"] = seed.case(org, p["expert"])
    return p


@pytest.fixture
def stand_in(admin: psycopg.Connection) -> Iterator[None]:
    made = make_stand_in(admin)
    yield
    remove_stand_in(admin, made)


async def test_the_issues_of_a_version_come_back_in_number_order(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    confirm_focus(admin, world["case"], world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await focus_issues(conn, world["case"])
        assert [(i.number, i.text) for i in found] == [(1, "Whether the result was acted on")]
        assert await focus_issues(conn, world["case"], 1) == found
        assert await focus_issues(conn, world["case"], 2) == []
    async with api_db.request(scope_for(world["outsider"])) as conn:
        assert await focus_issues(conn, world["case"]) == []


async def test_no_confirmed_version_means_not_done(api_db: Database, world: dict[str, uuid.UUID]) -> None:
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE


async def test_a_missing_table_means_not_done(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    if table_exists(admin):
        pytest.skip("the spot-check table exists; the absent case cannot be arranged")
    confirm_focus(admin, world["case"], world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE


@pytest.mark.usefixtures("stand_in")
async def test_a_version_with_no_sample_is_not_done(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    confirm_focus(admin, world["case"], world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE


@pytest.mark.usefixtures("stand_in")
@pytest.mark.parametrize(
    ("marks", "expected"),
    [
        (
            ["relevant", "not_relevant", "not_relevant"],
            SpotCheckOutcome(done=True, drawn=3, relevant=1, not_relevant=2),
        ),
        (["not_relevant", None], SpotCheckOutcome(done=False, drawn=2, relevant=0, not_relevant=1)),
    ],
    ids=["all_marked", "one_waiting"],
)
async def test_done_means_a_sample_was_drawn_and_every_item_marked(
    marks: list[str | None],
    expected: SpotCheckOutcome,
    api_db: Database,
    admin: psycopg.Connection,
    world: dict[str, uuid.UUID],
) -> None:
    version = confirm_focus(admin, world["case"], world["expert"])
    draw_sample(admin, world["case"], version, world["expert"], marks)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == expected
