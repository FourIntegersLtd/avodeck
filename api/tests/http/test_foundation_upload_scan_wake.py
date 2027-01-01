"""P0d: starting an upload wakes the scanner in the background and never waits for it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.scan import ScannerWake
from app.core.storage import CaseFileStorage
from tests.support.db import ClientFor
from tests.support.files import build_app, local_storage
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


class HangingScanner:
    def __init__(self) -> None:
        self.pings = 0

    async def ping(self) -> None:
        self.pings += 1
        await asyncio.Event().wait()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], storage: CaseFileStorage) -> FastAPI:
    app = build_app(api_db, auth_env, storage=storage, crypto=CaseCrypto(LocalKeyProvider.generate()))
    app.state.scanner = HangingScanner()
    app.state.scan_waker = ScannerWake(app.state.scanner)
    return app


async def test_starting_an_upload_is_not_held_up_by_a_scanner_that_never_wakes(
    app: FastAPI, seed: Seed, client_for: ClientFor
) -> None:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "owner"})
    case = seed.case(org, expert)
    body = {"kind": "records", "filename": "a.pdf", "size": 10, "sha256": "0" * 64}
    client = await client_for(expert)
    async with asyncio.timeout(5):
        first = await client.post(f"/v1/cases/{case}/uploads", json=body)
        second = await client.post(f"/v1/cases/{case}/uploads", json=body)
    assert first.status_code == 201 and second.status_code == 201
    assert app.state.scanner.pings == 1  # shared while the first wake is still going
    await app.state.scan_waker.aclose()
