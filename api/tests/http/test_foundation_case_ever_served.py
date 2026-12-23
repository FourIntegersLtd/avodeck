"""The case item says whether a report has ever been served, so the court step can stay short until then (U-076)."""

from __future__ import annotations

import pytest

from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_a_case_says_whether_a_report_was_ever_served(client_for: ClientFor, seed: Seed) -> None:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert)
    client = await client_for(expert)
    first = await client.get(f"/v1/cases/{case}")
    assert first.status_code == 200, first.text
    assert first.json()["ever_served"] is False

    served = seed.case(org, expert, status="served")
    assert (await client.get(f"/v1/cases/{served}")).json()["ever_served"] is True
