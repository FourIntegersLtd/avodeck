"""The two reads slice F's review-scope appendix and final check need from `core/contracts/focus.py` (decision 0039):

- `focus_issues(conn, case_id, version=None)`: the issues the expert confirmed in a version, in number order.
- `spot_check_outcome(conn, case_id)`: reads the one `focus_spot_checks` row for (case, current focus version)
  (migration 0231): how many entries were drawn (`entry_ids`) and how many were marked relevant and not relevant
  (`answers`). Done means a draw row exists and every drawn entry has an answer; a draw of no entries (an empty
  not-matched pile, F134) is done. No confirmed version, or no row yet (scoring not finished, F132), is not done.
Runs on the caller's connection under row-level security.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts.focus import SpotCheckOutcome, focus_issues, spot_check_outcome
from app.core.db import Database
from tests.fixtures.report.focus import confirm_focus, draw_sample
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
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


async def test_a_version_with_no_draw_row_yet_is_not_done(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    confirm_focus(admin, world["case"], world["expert"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE


async def test_a_draw_of_no_entries_is_done_with_nothing_drawn(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    version = confirm_focus(admin, world["case"], world["expert"])
    draw_sample(admin, world["case"], version, world["expert"], [])
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == SpotCheckOutcome(
            done=True, drawn=0, relevant=0, not_relevant=0
        )


@pytest.mark.parametrize(
    ("marks", "expected"),
    [
        (
            ["relevant", "not_relevant", "not_relevant"],
            SpotCheckOutcome(done=True, drawn=3, relevant=1, not_relevant=2),
        ),
        (["not_relevant", None], SpotCheckOutcome(done=False, drawn=2, relevant=0, not_relevant=1)),
        ([None, None], SpotCheckOutcome(done=False, drawn=2, relevant=0, not_relevant=0)),
    ],
    ids=["all_marked", "one_waiting", "none_marked"],
)
async def test_done_means_a_draw_row_exists_and_every_drawn_entry_has_an_answer(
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


async def test_only_the_row_of_the_current_version_counts(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    first = confirm_focus(admin, world["case"], world["expert"])
    draw_sample(admin, world["case"], first, world["expert"], ["not_relevant"])
    add_focus_version(admin, world["case"], 2, world["expert"], {"issues": [], "terms": []})
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE


async def test_someone_who_cannot_see_the_case_gets_not_done(
    api_db: Database, admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    version = confirm_focus(admin, world["case"], world["expert"])
    draw_sample(admin, world["case"], version, world["expert"], ["relevant"])
    async with api_db.request(scope_for(world["outsider"])) as conn:
        assert await spot_check_outcome(conn, world["case"]) == NOT_DONE
