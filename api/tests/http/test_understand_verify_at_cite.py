"""Flag `verify_at_cite` (decision 0039), slice D: a finding the expert has not checked yet is marked as such.

The timeline and one-consultation views already list suggested facts on pages the person has read. Each entry says
by itself whether it is checked (`checked`), so the screen marks it from the server's word and never guesses.
What is returned does not change; only the mark does.
"""

from __future__ import annotations

from datetime import date

import pytest

from tests.http.test_understand_routes_timeline import Case, _plain_lanes, _visit_kind
from tests.support.db import ClientFor
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _read(case: Case, page: int) -> None:
    version_page(case.admin, case.id, case.page(page), legacy=True)
    case.admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 20)",
        (case.id, case.page(page), case.expert),
    )


async def test_each_timeline_entry_says_whether_it_is_checked(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed)
    kind = _plain_lanes(case.pack)[0]["kinds"][0]
    verified = case.fact(kind, date(2024, 1, 1), page=1)
    edited = case.fact(kind, date(2024, 1, 2), page=1, status="edited")
    suggested = case.fact(kind, date(2024, 1, 3), page=2, status="suggested")
    _read(case, 2)
    resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    assert resp.status_code == 200, resp.text
    got = {e["fact_id"]: e for lane in resp.json()["lanes"] for e in lane["events"]}
    assert {k: (v["status"], v["checked"]) for k, v in got.items()} == {
        str(verified): ("verified", True),
        str(edited): ("edited", True),
        str(suggested): ("suggested", False),
    }
    chrono = {r["fact_id"] for r in resp.json()["chronology"]}
    assert str(suggested) in chrono  # still listed: only the mark is new


async def test_a_suggestion_on_an_unread_page_is_still_hidden(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed)
    kind = _plain_lanes(case.pack)[0]["kinds"][0]
    case.fact(kind, date(2024, 1, 3), page=2, status="suggested")
    resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    assert [e for lane in resp.json()["lanes"] for e in lane["events"]] == []


async def test_each_consultation_entry_says_whether_it_is_checked(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed)
    arriving = sorted(case.pack.arriving_kinds())[0]
    visit = case.fact(_visit_kind(case.pack), date(2024, 5, 15), page=1, available=date(2024, 5, 15))
    checked = case.fact(arriving, date(2024, 5, 14), page=2, available=date(2024, 5, 14))
    unchecked = case.fact(arriving, date(2024, 5, 13), page=3, available=date(2024, 5, 13), status="suggested")
    _read(case, 1)
    _read(case, 3)
    resp = await (await client_for(case.expert)).get(
        f"/v1/cases/{case.id}/consultations/{visit}", params={"as_seen": "true"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["entry"]["checked"] is True
    assert {e["fact_id"]: e["checked"] for e in body["visible"]} == {str(checked): True, str(unchecked): False}
