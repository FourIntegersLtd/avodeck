"""U-069: Preparing shows how long is left, worked out from the rate this run is actually reading pages at."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.features.pipeline import service


class _Ctx:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def progress(self, pct: int, **fields: Any) -> None:
        self.sent.append(fields)


def _run(monkeypatch: pytest.MonkeyPatch, reports: list[tuple[float, int]], total: int) -> list[int | None]:
    now = [100.0]
    monkeypatch.setattr("app.features.pipeline.service.time.monotonic", lambda: now[0])
    ctx = _Ctx()

    async def go() -> None:
        service._start_sort_clock(ctx)  # type: ignore[arg-type]
        for at, done in reports:
            now[0] = 100.0 + at
            await service._report_batch(ctx, None, done, total)  # type: ignore[arg-type]

    asyncio.run(go())
    return [sent.get("eta_seconds") for sent in ctx.sent]


def test_the_time_left_follows_the_measured_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, [(60.0, 10), (240.0, 20)], 40) == [180, 240]


def test_nothing_is_promised_before_a_page_is_read_or_after_the_last(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, [(30.0, 0), (60.0, 10)], 10) == [None, None]
