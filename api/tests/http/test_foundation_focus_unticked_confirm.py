"""The report's signing gate waits on `unticked_for_you_count(..., include_removed_issues=True)`, so the confirm on the
issues screen must bring it to 0, words of an issue taken out included; otherwise the expert could never sign.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.http.test_setup_focus_confirm import arrange, focus_on  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for

pytestmark = pytest.mark.anyio


async def test_a_confirm_clears_the_words_we_unticked_on_an_issue_taken_out(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Database
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where id = any(%s)",
        ([ids["pack"], ids["removed_issue_word"]],),  # the second sits on an issue the expert took out
    )

    async def count() -> int:
        async with api_db.request(scope_for(world["expert"])) as conn:
            return await focus.unticked_for_you_count(conn, world["case"], include_removed_issues=True)

    assert await count() == 2
    shown = (await client.get(url(world, "focus"))).json()
    done = await client.post(url(world, "focus/confirm"), json={"seen": shown["fingerprint"]})
    assert done.status_code == 200
    assert await count() == 0
