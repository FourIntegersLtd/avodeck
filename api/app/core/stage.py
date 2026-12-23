"""Where a case is in its pack's workflow, and where to carry on. The case itself and Today give the same answer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.contracts.today import CarryOn
from app.core.packs import PackLibrary

# Where a case is when nothing has recorded a step yet: before the bundle is ready it is at the first step,
# once served at the last, and in between at the step after the first (positions, not step names, so any
# pack's steps work; rule 11).
_EARLY = ("draft", "processing")
_LATE = ("served", "settled", "archived", "withdrawn", "deleted")


def stage_and_carry_on(packs: PackLibrary, case: Mapping[str, Any]) -> tuple[str | None, CarryOn | None]:
    """The case's step (never empty when the pack has steps) and that step's screens, in the pack's order."""
    steps = packs.combine(case["jurisdiction"], case["case_type"], case["specialty"]).workflow_steps()
    keys = [str(s["key"]) for s in steps]
    stage = str(case["stage"]) if case.get("stage") else None
    if stage is None and keys:
        if case["status"] in _EARLY:
            stage = keys[0]
        elif case["status"] in _LATE:
            stage = keys[-1]
        else:
            stage = keys[min(1, len(keys) - 1)]
    if stage is None:
        return None, None
    screens = next((s.get("screens") or [] for s in steps if str(s["key"]) == stage), [])
    return stage, CarryOn(step=stage, screens=[str(k) for k in screens])
