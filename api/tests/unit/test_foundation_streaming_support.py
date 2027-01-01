"""What the one-pass ingest needs of core (P2a): a memory-only file, a pinned read, a size refusal, a limit."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

from app.core import sandbox
from app.core.config import pipeline_hold_bytes
from app.core.scan import ClamdScanner, ScanOverLimits, ScanUnavailable
from tests.support.files import local_storage

pytestmark = pytest.mark.anyio


def test_a_memory_file_is_readable_by_path_and_gone_afterwards() -> None:
    with sandbox.memory_file(b"synthetic") as path:
        with open(path, "rb") as handle:
            assert handle.read() == b"synthetic"
    assert not os.path.exists(path)


def test_the_hold_limit_is_a_quarter_of_the_workers_memory() -> None:
    assert pipeline_hold_bytes({}) == 512 * 1024 * 1024
    assert pipeline_hold_bytes({"WORKER_MEMORY_MB": "8192"}) == 2048 * 1024 * 1024


async def test_clamd_saying_the_stream_is_too_big_is_its_own_error(monkeypatch: pytest.MonkeyPatch) -> None:
    scanner = ClamdScanner("127.0.0.1")

    async def reply(send: object) -> str:
        return "INSTREAM size limit exceeded. ERROR"

    monkeypatch.setattr(scanner, "_exchange", reply)

    async def chunks() -> AsyncIterator[bytes]:
        yield b"x"

    with pytest.raises(ScanOverLimits):
        await scanner.scan(chunks())
    assert issubclass(ScanOverLimits, ScanUnavailable)


async def test_a_read_says_which_version_it_got_and_can_ask_for_it_again(auth_env: dict[str, str]) -> None:
    storage = await local_storage(auth_env)
    try:
        await storage.put("cases/synthetic/one", b"first")
        data, version = await storage.get_pinned("cases/synthetic/one")
        assert data == b"first"
        assert (await storage.get_pinned("cases/synthetic/one", version=version))[0] == b"first"
    finally:
        await storage.aclose()
