"""N-046: the trial page numbers answer says whether the report is served, so the screen never guesses."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.errors import ApiError
from app.features.trial import repo
from app.features.trial import routes_concordance as routes

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("served", [True, False])
async def test_the_answer_says_whether_the_report_is_served(monkeypatch: pytest.MonkeyPatch, served: bool) -> None:
    async def no_bundle(conn: object, case_id: uuid.UUID) -> None:
        return None

    async def require(conn: object, case_id: uuid.UUID, **rule: object) -> uuid.UUID:
        if not served:
            raise ApiError("not_served", "The report has not been served yet.", 409)
        return uuid.uuid4()

    monkeypatch.setattr(repo, "current_bundle", no_bundle)
    monkeypatch.setattr(routes, "require_served", require)
    nothing: Any = None
    out = await routes.get_concordance(uuid.uuid4(), nothing, nothing, nothing)
    assert out.served is served
