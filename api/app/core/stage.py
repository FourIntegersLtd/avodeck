"""Where a case is in its pack's workflow, and where to carry on. The case itself and Today give the same answer."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.today import CarryOn
from app.core.packs import PackLibrary
from app.core.step_progress import METERS, Count, reached_steps

# Where a case is when nothing has recorded a step: before the bundle is ready it is at the first step and once
# served at the last. In between it is at the furthest step with work outstanding, counted from the case's own
# records (N-010), and with no work yet at the step after the first (positions, not step names, so any pack's
# steps work; rule 11).
_EARLY = ("draft", "processing")
_LATE = ("served", "settled", "archived", "withdrawn", "deleted")


def _furthest(steps: list[dict[str, Any]], counts: Mapping[str, Count]) -> str | None:
    """The furthest step with any work done, or the one after it once that is all done. None with no work yet."""
    meters = [[m for m in step.get("meters", []) if m in METERS] for step in steps]
    started = [i for i, names in enumerate(meters) if any(counts.get(m, (0, 0))[0] for m in names)]
    if not started:
        return None
    at = started[-1]
    if all(0 < counts[m][1] <= counts[m][0] for m in meters[at]):
        at = min(at + 1, len(steps) - 1)
    return str(steps[at]["key"])


async def furthest_steps(
    conn: AsyncConnection, packs: PackLibrary, cases: Sequence[Mapping[str, Any]], *, id_field: str = "id"
) -> dict[uuid.UUID, str]:
    """For the cases that are between prepared and served: the step their work has got to."""
    working = {c[id_field]: c for c in cases if c["status"] not in (*_EARLY, *_LATE)}
    found: dict[uuid.UUID, str] = {}
    for case_id, counts in (await reached_steps(conn, list(working))).items():
        case = working[case_id]
        steps = packs.combine(case["jurisdiction"], case["case_type"], case["specialty"]).workflow_steps()
        if at := _furthest(steps, counts):
            found[case_id] = at
    return found


def stage_and_carry_on(
    packs: PackLibrary, case: Mapping[str, Any], reached: str | None = None
) -> tuple[str | None, CarryOn | None]:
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
            stage = reached or keys[min(1, len(keys) - 1)]
    if stage is None:
        return None, None
    screens = next((s.get("screens") or [] for s in steps if str(s["key"]) == stage), [])
    return stage, CarryOn(step=stage, screens=[str(k) for k in screens])
