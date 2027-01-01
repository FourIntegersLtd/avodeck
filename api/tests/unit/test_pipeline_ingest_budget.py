"""The memory one process may spend holding whole files (P2a)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from app.features.pipeline import ingest, repo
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


async def test_two_jobs_sharing_one_budget_never_pass_it(monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"%PDF-1.7 synthetic" * 10
    budget = Budget(len(data) + 5)  # room for one of the two files
    monkeypatch.setattr(ingest, "_budget", budget)
    most = 0

    async def listed(prefix: str) -> list[str]:
        return [prefix]

    async def get_pinned(path: str, *, version: str | None = None) -> tuple[bytes, str | None]:
        await asyncio.sleep(0.01)
        return data, None

    async def decrypt(conn: Any, case_id: uuid.UUID, blob: bytes, *, purpose: str) -> bytes:
        return blob

    @contextlib.asynccontextmanager
    async def transaction() -> AsyncIterator[None]:
        yield None

    ctx: Any = SimpleNamespace(case_id=uuid.uuid4(), transaction=transaction)
    services: Any = SimpleNamespace(
        storage=SimpleNamespace(list=listed, get_pinned=get_pinned), crypto=SimpleNamespace(decrypt=decrypt)
    )
    sha256 = hashlib.sha256(data).hexdigest()

    async def job(name: str) -> None:
        nonlocal most
        doc = repo.IngestDocument(uuid.uuid4(), name, name, sha256, None, sha256, len(data), None, 0, len(data))
        files = ingest._Files(ctx, services)
        try:
            await files.load(doc)
            most = max(most, budget.used)
            await asyncio.sleep(0.05)
        finally:
            files.close()

    await asyncio.wait_for(asyncio.gather(job("a"), job("b")), 10)
    assert most <= budget.limit and budget.peak <= budget.limit and budget.used == 0
