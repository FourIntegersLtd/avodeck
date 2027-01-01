"""Slice F: the appendix asks whether the obligations can be trusted before it reads them."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest

from app.core.contracts import focus
from app.features.report import screening_appendix

pytestmark = pytest.mark.anyio


class Asked(Exception):
    pass


async def test_the_ledger_is_asked_for_its_state_before_its_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ledger_state`'s contract. An answer that remembers what it read (`ReadOnce`) would otherwise show the
    final check obligations read before the state it trusts them by."""
    order: list[str] = []

    async def issues(*_: Any) -> list[Any]:
        return []

    async def state(*_: Any) -> bool:
        order.append("state")
        return True

    async def history(*_: Any) -> list[Any]:
        order.append("history")
        raise Asked

    monkeypatch.setattr(focus, "focus_issues", issues)
    monkeypatch.setattr(screening_appendix, "ledger_state", state)
    monkeypatch.setattr(screening_appendix, "obligation_history", history)
    pack = cast(Any, type("Pack", (), {"language": "en-GB"})())
    with pytest.raises(Asked):
        await screening_appendix.appendix_lines(cast(Any, None), uuid.uuid4(), pack, page_nos={}, seen=())
    assert order == ["state", "history"]
