"""Slice F, N-041: the report screen's opinion count is the writing screens' count (`answered_count`)."""

from __future__ import annotations

import uuid

import pytest
from psycopg import AsyncConnection

from app.core.contracts.step_meters import answered_count
from app.core.crypto import CaseCrypto
from app.core.packs import MergedPack
from tests.fixtures.report.world import World
from tests.http.test_report_final_check import (  # noqa: F401 - fixtures
    aconn,
    app,
    combo,
    model,
    reads,
    storage,
    worker_db,
    world,
)
from tests.support.db import ClientFor

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("model")]


async def test_the_opinion_section_shows_the_writing_screens_count(
    client_for: ClientFor,
    world: World,  # noqa: F811
) -> None:
    async def count(conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, pack: MergedPack) -> tuple[int, int]:
        return 1, 3

    with answered_count.override(count):
        out = (await (await client_for(world.expert)).get(world.url("report"))).json()
    [opinion] = [s for s in out["sections"] if s["total"] is not None]
    assert (opinion["done"], opinion["total"]) == (1, 3)
