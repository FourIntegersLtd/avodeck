"""Where a case is in its pack's workflow, and where to carry on. The case itself and Today give the same answer."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.step_meters import answered_count
from app.core.contracts.today import CarryOn
from app.core.crypto import CaseCrypto
from app.core.packs import PackLibrary
from app.core.step_progress import ANSWERED_METER, METERS, Count, finished, reached_steps

# Where a case is when nothing has recorded a step: before the bundle is ready it is at the first step and once
# served at the last. In between it is at the furthest step with work outstanding, counted from the case's own
# records (N-010), and with no work yet at the step after the first (positions, not step names, so any pack's
# steps work; rule 11).
_EARLY = ("draft", "processing")
_LATE = ("served", "settled", "archived", "withdrawn", "deleted")


def _meters(step: Mapping[str, Any]) -> list[str]:
    return [m for m in step.get("meters", []) if m in METERS]


def _last_started(steps: list[dict[str, Any]], counts: Mapping[str, Count]) -> int | None:
    started = [i for i, step in enumerate(steps) if any(counts.get(m, (0, 0))[0] for m in _meters(step))]
    return started[-1] if started else None


async def furthest_steps(
    conn: AsyncConnection,
    packs: PackLibrary,
    cases: Sequence[Mapping[str, Any]],
    *,
    id_field: str = "id",
    crypto: CaseCrypto | None = None,
) -> dict[uuid.UUID, str]:
    """For the cases that are between prepared and served: the furthest step with any work done, or the one after
    it once that is all done. No entry with no work yet.

    With `crypto`, whether questions are answered is the writing slice's rule (`contracts/step_meters.py`), asked
    only when that decides it: a saved opinion is work, but not always an answer.
    """
    working = {c[id_field]: c for c in cases if c["status"] not in (*_EARLY, *_LATE)}
    found: dict[uuid.UUID, str] = {}
    for case_id, counts in (await reached_steps(conn, list(working))).items():
        case = working[case_id]
        pack = packs.combine(case["jurisdiction"], case["case_type"], case["specialty"])
        steps = pack.workflow_steps()
        at = _last_started(steps, counts)
        if at is None:
            continue
        meters = _meters(steps[at])
        done = finished(counts, meters)
        if done and ANSWERED_METER in meters and crypto is not None and answered_count.registered:
            answered = await answered_count.get()(conn, crypto, case_id, pack)
            done = finished({**counts, ANSWERED_METER: answered}, meters)
        if done:
            at = min(at + 1, len(steps) - 1)
        found[case_id] = str(steps[at]["key"])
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
