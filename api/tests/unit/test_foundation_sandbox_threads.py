"""A parser child runs its maths libraries on one thread.

numpy's and scipy's OpenBLAS each start a thread per host CPU and reserve address space for every one. On a
many-CPU Linux host that passes the child's address-space limit and the child exits (status 1) before its call ends.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from app.core import sandbox
from app.core.config import SandboxSettings
from tests.support import sandbox_thread_fns as fns

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
async def pool() -> AsyncIterator[None]:
    await sandbox.start(SandboxSettings(pool_size=1))
    yield
    await sandbox.stop()


async def test_a_child_is_given_one_thread_per_maths_library_whatever_the_worker_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in fns.POOL_VARIABLES:
        monkeypatch.setenv(name, "64")
    assert await sandbox.run(fns.pool_variables) == dict.fromkeys(fns.POOL_VARIABLES, "1")
