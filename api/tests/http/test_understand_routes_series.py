"""The timeline carries each lane's series bars and, on each entry in a bar, its series key (item 5)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from tests.http.test_understand_routes_timeline import Case
from tests.support.db import ClientFor
from tests.support.packs import BOTH, LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.specialty)
async def test_lanes_carry_their_series_and_entries_their_series_key(
    combo: Combo, client_for: ClientFor, seed: Seed
) -> None:
    case = Case(seed, combo)
    # the rule that joins issues days apart; a same-day rule has its own test below
    lane = next(lane for lane in case.pack.lanes() if lane.get("series", {}).get("max_gap_days", 0) > 0)
    rule: dict[str, Any] = lane["series"]
    fields: dict[str, Any] = {name: "zz" for name in rule["same"]}
    start = date(2024, 3, 1)
    ids = [case.fact(rule["kinds"][0], start + timedelta(days=20 * i), page=i + 1, **fields) for i in range(3)]
    lone = case.fact(rule["kinds"][0], start, page=9, **dict[str, Any]({name: "other" for name in rule["same"]}))
    resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    assert resp.status_code == 200
    body = {item["key"]: item for item in resp.json()["lanes"]}[lane["key"]]
    assert len(body["series"]) == 1
    bar = body["series"][0]
    assert bar["count"] == 3 and bar["fact_ids"] == [str(i) for i in ids]
    assert (bar["first"], bar["last"]) == ("2024-03-01", "2024-04-10")
    keys = {e["fact_id"]: e["series_key"] for e in body["events"]}
    assert {keys[str(i)] for i in ids} == {bar["key"]}
    assert keys[str(lone)] is None


async def test_one_test_repeated_on_one_day_is_one_bar(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed, LAUNCH)
    lane = next(lane for lane in case.pack.lanes() if lane.get("series", {}).get("max_gap_days") == 0)
    rule: dict[str, Any] = lane["series"]
    kind, day = rule["kinds"][0], date(2024, 3, 1)
    words: dict[str, Any] = {name: "zz" for name in rule["same"]}
    ids = [case.fact(kind, day, page=i + 1, **words) for i in range(2)]
    case.fact(kind, day + timedelta(days=1), page=3, **words)
    resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    body = {item["key"]: item for item in resp.json()["lanes"]}[lane["key"]]
    assert [(bar["first"], bar["last"], bar["fact_ids"]) for bar in body["series"]] == [
        ("2024-03-01", "2024-03-01", [str(i) for i in ids])
    ]
