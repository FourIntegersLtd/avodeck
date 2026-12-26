"""While an opinion check is with the model, its `ai_calls` row is not yet committed, so signing cannot see it: the
request holds the case's wording lock, shared, which signing must take alone (slice F). Two checks do not wait for
each other. Made-up words only.
"""

# ruff: noqa: F811  (the lint tests' fixtures)

from __future__ import annotations

from typing import Any

import anyio
import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.features.write.services import WriteServices, configure
from tests.fixtures.write.world import World
from tests.http.test_write_opinion_ai_lint import (  # noqa: F401  (fixtures and helpers)
    Names,
    app,
    combo,
    lint,
    reads,
    save,
    world,
)
from tests.support.ai import CELL_ENV, cell
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio

HELD = (
    "select count(*) from pg_locks l join pg_stat_activity a using (pid)"
    " where l.locktype = 'advisory' and l.granted and l.mode = 'ShareLock' and a.usename = 'app_api'"
    " and a.datname = current_database()"
)


class Together:
    """A model that answers only once `expected` checks are with it, noting the locks held then."""

    def __init__(self, admin: psycopg.Connection, expected: int) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]
        self.admin, self.expected, self.arrived = admin, expected, 0
        self.all_in = anyio.Event()
        self.held: list[int] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.arrived += 1
        if self.arrived == self.expected:
            row = self.admin.execute(HELD).fetchone()
            assert row is not None
            self.held.append(int(row[0]))
            self.all_in.set()
        with anyio.fail_after(10):
            await self.all_in.wait()
        return ModelResponse(output={"issues": []}, input_tokens=100, output_tokens=10)


@pytest.mark.parametrize("at_once", [1, 2])
async def test_an_opinion_check_holds_the_wording_lock_shared_while_the_model_answers(
    client_for: ClientFor, world: World, admin: psycopg.Connection, app: Any, reads: Any, at_once: int
) -> None:
    model = Together(admin, at_once)
    configure(WriteServices(kit=AiKit(cell(), model), crypto=app.state.crypto, reads=reads, names=Names()))
    try:
        expert = await client_for(world.expert)
        await save(expert, world)
        answers: list[int] = []

        async def ask() -> None:
            answers.append((await lint(expert, world)).status_code)

        async with anyio.create_task_group() as tasks:
            for _ in range(at_once):
                tasks.start_soon(ask)
        assert answers == [200] * at_once, "neither waited for the other"
        assert model.held == [at_once], "each holds it until its answer is stored"
        row = admin.execute(HELD).fetchone()
        assert row == (0,), "and lets it go with its transaction"
    finally:
        configure(None)
