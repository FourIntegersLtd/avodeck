"""A verified fact flagged "Please check" (needs_recheck) is not reported as checked (decision 0039, slice D).

The reader shows such a fact as "Please check"; the timeline and one-consultation views must say the same.
The mark is also required on the models, so a missing value can never read as checked.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.features.understand.routes_consultation import Entry
from app.features.understand.timeline_models import Event
from tests.http.test_understand_routes_timeline import Case, _plain_lanes, _visit_kind
from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _recheck(case: Case, fact: uuid.UUID) -> None:
    case.admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for) values (%s, %s, 'recheck')", (case.id, fact)
    )


def test_the_checked_mark_has_no_default() -> None:
    assert Event.model_fields["checked"].is_required()
    assert Entry.model_fields["checked"].is_required()


async def test_a_timeline_entry_that_needs_a_recheck_is_not_checked(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed)
    kind = _plain_lanes(case.pack)[0]["kinds"][0]
    plain = case.fact(kind, date(2024, 1, 1), page=1)
    flagged = case.fact(kind, date(2024, 1, 2), page=1, status="edited")
    _recheck(case, flagged)
    resp = await (await client_for(case.expert)).get(f"/v1/cases/{case.id}/timeline")
    assert resp.status_code == 200, resp.text
    got = {e["fact_id"]: e["checked"] for lane in resp.json()["lanes"] for e in lane["events"]}
    assert got == {str(plain): True, str(flagged): False}


async def test_a_consultation_entry_that_needs_a_recheck_is_not_checked(client_for: ClientFor, seed: Seed) -> None:
    case = Case(seed)
    arriving = sorted(case.pack.arriving_kinds())[0]
    visit = case.fact(_visit_kind(case.pack), date(2024, 5, 15), page=1, available=date(2024, 5, 15))
    plain = case.fact(arriving, date(2024, 5, 14), page=2, available=date(2024, 5, 14))
    flagged = case.fact(arriving, date(2024, 5, 13), page=3, available=date(2024, 5, 13))
    _recheck(case, flagged)
    resp = await (await client_for(case.expert)).get(
        f"/v1/cases/{case.id}/consultations/{visit}", params={"as_seen": "true"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert {e["fact_id"]: e["checked"] for e in body["visible"]} == {str(plain): True, str(flagged): False}
    _recheck(case, visit)
    resp = await (await client_for(case.expert)).get(
        f"/v1/cases/{case.id}/consultations/{visit}", params={"as_seen": "true"}
    )
    assert resp.json()["entry"]["checked"] is False
