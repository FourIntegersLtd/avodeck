"""Today and the profile screen count the same five parts of the profile."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.features.setup.routes_profile import _profile
from app.features.setup.today import profile_incomplete
from tests.support.db import scope_for
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_today_counts_the_parts_the_profile_screen_says_are_missing(seed: Seed, api_db: Database) -> None:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    case = seed.case(org, expert, status="active", packs=LAUNCH.case_row())
    state = SimpleNamespace(packs=default_library(), region="uk")
    request: Any = SimpleNamespace(app=SimpleNamespace(state=state))
    async with api_db.request(scope_for(expert)) as conn:
        profile, _ = await _profile(conn, request)
        card: Any = SimpleNamespace(case_id=case)
        [item] = await profile_incomplete(conn, [card])
    assert len(profile.missing_steps) == 5
    assert item.count == 5
