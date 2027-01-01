"""The memory one process may spend holding whole files (P2a)."""

from __future__ import annotations

import asyncio

import pytest

from app.features.pipeline.ingest import Budget

pytestmark = pytest.mark.anyio


async def test_two_large_files_never_pass_the_shared_limit_together() -> None:
    budget = Budget(100)
    most = 0

    async def hold(size: int) -> None:
        nonlocal most
        taken = await budget.take(size)
        most = max(most, budget.used)
        await asyncio.sleep(0.01)
        budget.give(taken)

    await asyncio.wait_for(asyncio.gather(hold(70), hold(70), hold(250), hold(70)), 5)
    assert most <= 100 and budget.used == 0


def test_taking_without_waiting_refuses_what_does_not_fit() -> None:
    budget = Budget(100)
    assert budget.try_take(60)
    assert not budget.try_take(60)
    budget.give(60)
    assert budget.used == 0 and budget.peak == 60
