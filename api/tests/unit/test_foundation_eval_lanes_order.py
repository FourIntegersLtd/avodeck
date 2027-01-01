"""The accuracy run with pages that arrive one by one: its requests do not depend on timing."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.evals import lanes_live
from app.features.pipeline import progressive

pytestmark = pytest.mark.anyio


async def test_no_page_is_extracted_before_every_page_is_read_and_the_order_is_the_shuffled_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def pages(_ctx: Any) -> Any:
        return list(range(1, 41))

    async def extract(ctx: Any, _services: Any, splitting: Any, reading: Any) -> bool:
        seen.append((splitting.done(), reading.done(), await progressive._pages(ctx)))
        return True

    monkeypatch.setattr(progressive, "_pages", pages)
    monkeypatch.setattr(progressive, "_extract_as_ready", extract)
    with lanes_live._environment({}, str):
        splitting, reading = asyncio.create_task(asyncio.sleep(0)), asyncio.create_task(asyncio.sleep(0.05))
        ctx: Any = None
        assert await progressive._extract_as_ready(ctx, ctx, splitting, reading)
    assert seen == [(True, True, lanes_live.send_order(range(1, 41)))]
    put_back: list[Any] = [progressive._pages, progressive._extract_as_ready]
    assert put_back == [pages, extract]
