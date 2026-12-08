"""Slice A: the window of pages one sandbox cut takes never holds a page that is already settled (DP-09 review P5).

A page whose cut failed on its own, or one already cut and waiting for its page to ask, must not be in a later window:
a bad page left in a window times out that window again, and enough of those mark a healthy document damaged and lose
its good pages. Pages start in any order, so the bad page here is in the middle of the window and asks last. Page
numbers only; no patient text.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import sandbox
from app.features.pipeline import repo, service

pytestmark = pytest.mark.anyio

BAD = 2  # the page whose cut never completes, alone or in any window


class Stand:
    """Stands in for the sandbox: a cut with the bad page in it times out; every call is kept."""

    def __init__(self) -> None:
        self.calls: list[list[int]] = []

    async def run(self, fn: Any, path: str, pages: list[int]) -> list[bytes]:
        self.calls.append(list(pages))
        if BAD in pages:
            raise sandbox.SandboxError("timed_out")
        return [f"page{p}".encode() for p in pages]


@contextlib.asynccontextmanager
async def transaction() -> AsyncIterator[None]:
    yield None


async def test_a_page_that_failed_alone_or_is_already_cut_is_not_in_a_later_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand, damaged = Stand(), []

    async def mark_damaged(conn: Any, document_id: uuid.UUID) -> None:
        damaged.append(document_id)

    monkeypatch.setattr(sandbox, "run", stand.run)
    monkeypatch.setattr(repo, "mark_damaged", mark_damaged)
    source = service._Source(SimpleNamespace(transaction=transaction), SimpleNamespace(), uuid.uuid4())  # type: ignore[arg-type]
    source.path = Path("document.pdf")
    source.wanted = list(range(20))

    assert await source.cut(1) == b"page1"  # window 1..16 times out; each page alone: only the bad page fails
    await source.finished_one(1)  # its page is done, as the caller does
    assert await source.cut(0) == b"page0", "a healthy page was lost to the bad page left in its window"
    with pytest.raises(sandbox.SandboxError):
        await source.cut(BAD)  # the bad page asks last, and is reported lost

    assert not damaged and not source.abandoned, "the document was marked damaged by one bad page"
    assert source.timeouts == 2, "the bad page was cut (and timed out) more than the window and its own try"
    # calls: the 1..16 window, then each of its pages alone (16 calls); the next call is page 0's window
    assert stand.calls[17:] == [[0, 17, 18, 19]], "the window held a page that was already cut or had failed alone"
