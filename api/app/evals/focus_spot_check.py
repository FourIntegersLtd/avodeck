"""`make eval-focus-spot-check`: what the screening does with recorded answers over the planted bundles (P7a).

Offline and free: no model, network or database. Each bundle of the focused review holds one issue. The report lists,
as counts and row ids, how its rows were graded by answers stored beside it, and says where each answer came from. A
bundle without answers is "not run"; no answer is ever made up to fill a row. It holds no entry text, no values and
no shares. No product code may import it (`tests/guards/test_foundation_evals_boundary.py`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.evals.focus_routes import Bundle

ISSUE = "i1"  # a bundle holds one issue
GRADES = ("clear", "may", "none", "cannot_assess")
NOT_RETURNED, FAILED = "not returned", "failed"
CATEGORIES = (*GRADES, NOT_RETURNED, FAILED)
LISTED = ("clear", "may", FAILED)  # the categories whose row ids are written out

HAND_MADE = "hand-made answers: written by a person, not given by a model"

_HEAD = """# Focused review: spot check on recorded answers

Made by `make -C api eval-focus-spot-check`. Offline and free. Do not edit by hand.

Counts and row ids over the planted bundles, which hold invented entries only. Every row is one entry on a page of its
own, screened for the bundle's one issue. A row is **planted** when it was written to bear on that issue.

- **not returned**: no answer came back for the row.
- **failed**: an answer came back and the product's own checks refused it. It is never counted as `none`.

## What this cannot show

Recorded and hand-made answers cannot show accuracy on real records, speed, cost, or how a live model grades. They
show only what the product's checks make of the answers that are stored.
"""


@dataclass(frozen=True)
class Result:
    """One bundle and its issue: ids by category when it ran, the reason when it did not."""

    topic: str
    rows: int
    planted: tuple[str, ...]
    reason: str = ""  # why it was not run; empty when it ran
    source: str = ""
    ids: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    issue: str = ISSUE


def _planted(bundle: Bundle) -> tuple[str, ...]:
    return tuple(row["id"] for row in bundle.rows if row["planted"])


def not_run(bundle: Bundle, reason: str) -> Result:
    return Result(bundle.topic, len(bundle.rows), _planted(bundle), reason=reason)


def result(bundle: Bundle, verdicts: Mapping[str, str], source: str) -> Result:
    """`verdicts`: row id to a grade or `failed`. A row it leaves out was not returned."""
    ids = {
        category: tuple(row["id"] for row in bundle.rows if verdicts.get(row["id"], NOT_RETURNED) == category)
        for category in CATEGORIES
    }
    return Result(bundle.topic, len(bundle.rows), _planted(bundle), source=source, ids=ids)


def render(results: Sequence[Result]) -> str:
    ran = [each for each in results if not each.reason]
    lines = [_HEAD, "## Where the answers came from", ""]
    if ran:
        lines += [f"- {each.topic}: {each.source}" for each in ran]
        lines.append("")
    lines.append(f"Bundles with answers: {len(ran)}. Bundles not run: {len(results) - len(ran)}.")
    lines += ["", "## Bundles", "", "| bundle | issue | rows | planted | result |", "|---|---|---|---|---|"]
    for each in results:
        outcome = f"not run: {each.reason}" if each.reason else "ran"
        lines.append(f"| {each.topic} | {each.issue} | {each.rows} | {len(each.planted)} | {outcome} |")
    for each in ran:
        lines += ["", f"## {each.topic}, issue {each.issue}", "", "| grade | rows | planted |", "|---|---|---|"]
        for category in CATEGORIES:
            found = each.ids[category]
            lines.append(f"| {category} | {len(found)} | {len(set(found) & set(each.planted))} |")
        lines.append("")
        for category in LISTED:
            marked = [f"{row} (planted)" if row in each.planted else row for row in each.ids[category]]
            lines.append(f"- {category}: {' '.join(marked) or 'no rows'}")
    return "\n".join(lines) + "\n"
