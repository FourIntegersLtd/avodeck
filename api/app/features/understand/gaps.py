"""Gaps on the timeline (docs/design/timeline-v2-followups.md, item 4): for each open thing to look at, how long
it waited from its earliest shown evidence to the first later entry the check counts as action, and whether the
records simply go quiet there. Code decides all of it; the words are keys the web app turns into text.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts import record_gaps
from app.core.packs import MergedPack
from app.features.understand import repo
from app.features.understand.timeline_models import Gap

ACTION_KEYS = ("action_kinds", "acknowledged_kinds", "followup_kinds", "or_kinds")
NONE_AFTER = "timeline.gap.none_after"
NO_ACTION_AFTER = "timeline.gap.no_action_after"
RECORDS_QUIET = "records_quiet"


@dataclass(frozen=True)
class Finding:
    id: uuid.UUID
    check_key: str
    rule: str
    evidence_fact_ids: list[uuid.UUID]


async def open_findings(conn: AsyncConnection, case_id: uuid.UUID) -> list[Finding]:
    cur = await conn.execute(
        "select id, check_key, rule, evidence_fact_ids from app.findings where case_id = %s and status = 'open'",
        (case_id,),
    )
    return [Finding(id=r[0], check_key=r[1], rule=r[2], evidence_fact_ids=list(r[3])) for r in await cur.fetchall()]


def _action_kinds(check: dict[str, Any] | None) -> set[str]:
    return {str(k) for key in ACTION_KEYS for k in (check or {}).get(key, [])}


def _day(fact: repo.SeenFact) -> date:
    assert fact.event_date is not None
    return fact.event_date


def _when(fact: repo.SeenFact) -> tuple[date, int]:
    return _day(fact), fact.page_no


class _InOrder:
    """Dated entries by day then page, to find the first one after a day without going through them all."""

    def __init__(self, facts: Sequence[repo.SeenFact]) -> None:
        self._facts = sorted(facts, key=_when)
        self.days = [_day(f) for f in self._facts]
        self._by_kinds: dict[frozenset[str], tuple[list[repo.SeenFact], list[date]]] = {
            frozenset(): (self._facts, self.days)
        }

    def first_after(self, day: date, kinds: frozenset[str]) -> repo.SeenFact | None:
        """The first entry later than `day`, of one of `kinds` when any are given."""
        if kinds not in self._by_kinds:
            of_kind = [f for f in self._facts if f.kind in kinds]
            self._by_kinds[kinds] = of_kind, [_day(f) for f in of_kind]
        facts, days = self._by_kinds[kinds]
        at = bisect_right(days, day)
        return facts[at] if at < len(facts) else None


async def assemble(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    findings: Sequence[Finding],
    shown: Sequence[repo.SeenFact],
    visible: Sequence[repo.SeenFact],
) -> list[Gap]:
    """The visible entries are put in order once and the quiet spells read once, however many findings there are."""
    checks = {str(c["key"]): c for c in pack.checks()}
    shown_by_id = {f.fact_id: f for f in shown if f.event_date is not None}
    starts = [
        (found, min(evidence, key=_when))
        for found in findings
        if (evidence := [shown_by_id[i] for i in found.evidence_fact_ids if i in shown_by_id])
    ]
    if not starts:
        return []
    dated = _InOrder([f for f in visible if f.event_date is not None])
    latest = max([_day(start) for _, start in starts] + dated.days[-1:])
    spells = await record_gaps.gaps_overlapping(conn, case_id, min(_day(start) for _, start in starts), latest)
    out: list[tuple[date, int, Gap]] = []
    for found, start in starts:
        begin = _day(start)
        kinds = _action_kinds(checks.get(found.check_key))
        after = dated.first_after(begin, frozenset())
        end_fact = dated.first_after(begin, frozenset(kinds)) if kinds else after
        end = _day(end_fact) if end_fact else max([begin] + dated.days[-1:])
        quiet = [
            g
            for g in spells
            if g.gap_start <= end
            and g.gap_end >= begin
            and (g.source_type == start.source or (g.fact_kind is not None and g.fact_kind in kinds))
        ]
        kind = RECORDS_QUIET if quiet else found.rule
        if end_fact or (after and quiet):
            label = f"timeline.gap.{kind}"
        else:
            label = NO_ACTION_AFTER if after else NONE_AFTER
        out.append(
            (
                begin,
                start.page_no,
                Gap(
                    finding_id=found.id,
                    from_fact_id=start.fact_id,
                    to_fact_id=end_fact.fact_id if end_fact else None,
                    days=(end - begin).days,
                    kind=kind,
                    label_key=label,
                ),
            )
        )
    out.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in out]


async def build(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    shown: Sequence[repo.SeenFact],
    visible: Sequence[repo.SeenFact],
) -> list[Gap]:
    """Gaps starting at an entry in `shown` (the timeline's window); `visible` is everything the person may see."""
    return await assemble(conn, case_id, pack, await open_findings(conn, case_id), shown, visible)
