"""`make eval-focus-spot-check`: what the screening does with recorded answers over the planted bundles (P7a).

Offline and free: no model, network or database. Each bundle of the focused review holds one issue. The report lists,
as counts and row ids, how its rows were graded by answers stored beside it, and says where each answer came from. A
bundle without answers is "not run"; no answer is ever made up to fill a row. It holds no entry text, no values and
no shares. No product code may import it (`tests/guards/test_foundation_evals_boundary.py`).
"""

from __future__ import annotations

import argparse
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.packs import REPO
from app.evals import focus_routes
from app.evals.focus_routes import Bundle, Row
from app.features.pipeline import focus_read
from app.features.pipeline.focus import Word

OUT = REPO / "evals" / "focus-spot-check.md"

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


# The stored answers ---------------------------------------------------------------------------------------------


def prompt_version() -> str:
    return focus_read.PROMPT_VERSION


def graded(bundle: Bundle, rows: Sequence[Row], answer: Any) -> dict[str, str]:
    """The only contact with the product's parser and checks: row id to a grade or `failed`.

    A row stands on the page numbered by its place in the bundle, so its words are `p<place>w<n>`, as a stored answer
    must name them. An answer broken as a whole fails every row sent with it."""
    place = {row["id"]: n for n, row in enumerate(bundle.rows, start=1)}
    items = [
        focus_read.Item(
            uuid.uuid5(uuid.NAMESPACE_URL, row["id"]),
            uuid.uuid5(uuid.NAMESPACE_URL, row["id"]),
            tuple(Word(f"p{place[row['id']]}w{n}", text) for n, text in enumerate(row["text"].split(), start=1)),
        )
        for row in rows
    ]
    reasons = [reason.key for reason in bundle.pack.focus_raise_reasons()]
    reads = focus_read.checked(items, answer, reasons, issues=1) if isinstance(answer, Mapping) else {}
    return {
        row["id"]: reads[item.entry_id].grade if item.entry_id in reads else FAILED
        for row, item in zip(rows, items, strict=True)
    }


def spot(bundle: Bundle) -> Result:
    """The bundle's stored answers (`ai_read/<topic>.json` beside it, or why there are none to use)."""
    path = bundle.folder / "ai_read" / f"{bundle.topic}.json"
    if not path.exists():
        return not_run(bundle, "no recorded answers")
    try:
        data = json.loads(path.read_text())
        version = data["prompt_version"]
        batches = [([str(i) for i in batch["rows"]], batch["answer"]) for batch in data["batches"]]
    except (ValueError, KeyError, TypeError):
        return not_run(bundle, "the answers file cannot be read")
    if version != prompt_version():
        return not_run(bundle, "the recorded answers are for another prompt")
    if data.get("hand_made") is True:
        source = HAND_MADE
    elif model := data.get("model_id"):
        source = f"recorded answers of the model {model}"
    else:
        return not_run(bundle, "the answers do not say where they came from")
    if not batches:
        return not_run(bundle, "the answers file holds no answers")
    rows = {row["id"]: row for row in bundle.rows}
    if any(i not in rows for ids, _ in batches for i in ids):
        return not_run(bundle, "the answers name a row the bundle does not hold")
    verdicts: dict[str, str] = {}
    for ids, answer in batches:
        for row, verdict in graded(bundle, [rows[i] for i in ids], answer).items():
            if verdicts.get(row) not in GRADES:  # a retry may mend a failure; a stored grade is not asked again
                verdicts[row] = verdict
    return result(bundle, verdicts, source)


# The command ---------------------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals.focus_spot_check", description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the report")
    out = parser.parse_args(argv).out
    out.write_text(render([spot(focus_routes.load(path)) for path in focus_routes.bundle_files()]))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
