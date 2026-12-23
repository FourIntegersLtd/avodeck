"""Slice F, N-039: "every part the court asks for" is worked out from what the built report contains. A part
the build can find is never a hand tick; a hand tick stays only for parts no build can detect (under the launch
pack: the literature, the matters in the expert's own knowledge, the tests and examinations, and any
qualification of an opinion)."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.core.db import Database
from tests.fixtures.report.world import Reads, World, make_ready
from tests.http.test_report_final_check import (  # noqa: F401 - fixtures
    aconn,
    app,
    build_now,
    check_now,
    combo,
    failed,
    model,
    reads,
    storage,
    worker_db,
    world,
)
from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("model")]

# launch content key -> the report section whose presence proves it
FOUND = {
    "qualifications": "cv",
    "instructions": "instructions",
    "range_of_opinion": "range_of_opinion",
    "summary": "summary",
    "duty_and_truth": "declarations",
}
BY_HAND = {"literature", "own_knowledge", "tests", "qualified_opinion"}


def tick(admin: psycopg.Connection, w: World, keys: set[str]) -> None:
    admin.execute("update app.report_settings set addressed_contents = %s where case_id = %s", (list(keys), w.case))


async def checklist(client_for: ClientFor, w: World) -> dict[str, dict[str, Any]]:
    out = (await (await client_for(w.expert)).get(w.url("report"))).json()["checklist"]
    return {i["key"]: i for i in out["items"]}


async def test_parts_the_build_contains_count_without_a_tick(
    client_for: ClientFor,
    worker_db: Database,  # noqa: F811
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
) -> None:
    if world.combo.codes[0] != "gb-eaw":
        pytest.skip("the launch pack's parts")
    await make_ready(seed, admin, aconn, world, reads)
    tick(admin, world, BY_HAND)
    await build_now(client_for, worker_db, world)
    assert "required_contents_present" not in failed(await check_now(client_for, worker_db, world))
    items = await checklist(client_for, world)
    for key, section in FOUND.items():
        assert (items[key]["automatic"], items[key]["section"], items[key]["done"]) == (True, section, True), key
    for key in BY_HAND:
        assert (items[key]["automatic"], items[key]["done"]) == (False, True), key


async def test_a_part_that_is_not_in_the_built_report_fails_even_when_ticked(
    client_for: ClientFor,
    worker_db: Database,  # noqa: F811
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
) -> None:
    if world.combo.codes[0] != "gb-eaw":
        pytest.skip("the launch pack's parts")
    await make_ready(seed, admin, aconn, world, reads)  # every part ticked
    admin.execute("delete from app.report_section_texts where case_id = %s and section = 'summary'", (world.case,))
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)
    assert failed(run)["required_contents_present"]["fix"] == {"screen": "S16", "item": "summary"}
    assert (await checklist(client_for, world))["summary"]["done"] is False


async def test_a_part_whose_section_this_case_type_does_not_have_is_still_a_hand_tick(
    client_for: ClientFor,
    worker_db: Database,  # noqa: F811
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
) -> None:
    if world.combo.codes[0] == "gb-eaw":
        pytest.skip("the fixture pack has no section for this part")
    await make_ready(seed, admin, aconn, world, reads)
    await build_now(client_for, worker_db, world)
    items = await checklist(client_for, world)
    assert (items["qualifications"]["automatic"], items["qualifications"]["done"]) == (False, True)
