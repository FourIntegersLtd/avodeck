"""The picture hash in a real parser child under the production limits.

The value is pinned: stored hashes are compared with new ones, so it must never change for the same thumbnail. The
fixture is a synthetic page's thumbnail, made by `render.render`.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.core import sandbox
from app.core.config import SandboxSettings
from app.features.pipeline import parsing
from tests.support import sandbox_thread_fns as fns

pytestmark = pytest.mark.anyio

THUMBNAIL = (Path(__file__).parents[1] / "fixtures" / "pipeline" / "hash_thumbnail.jpg").read_bytes()
HASH = -7053166851712425759


@pytest.fixture(autouse=True)
async def pool() -> AsyncIterator[None]:
    await sandbox.start(SandboxSettings(pool_size=1), prewarm=("app.features.pipeline.parsing",))
    yield
    await sandbox.stop()


async def test_a_thumbnail_is_hashed_in_a_child_to_the_same_value_as_before() -> None:
    assert await sandbox.run(parsing.picture_hash, THUMBNAIL) == HASH


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc; the address-space limit is Linux only")
async def test_hashing_a_picture_starts_no_maths_thread_pool_in_the_child() -> None:
    value, threads = await sandbox.run(fns.hash_then_count_threads, THUMBNAIL)
    assert value == HASH
    assert threads <= 2, "the call's own thread and the parent watcher; a pool grows with the host's CPUs"
