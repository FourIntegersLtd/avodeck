"""What focused review's screening took for one case: the four marks and each batch's cost (evals/focus-measurement.md).

    poetry run python -m app.features.pipeline.focus_measure CASE_ID [--recorded]

Run as the worker role (`DATABASE_URL_DIRECT`). It writes counts, token numbers and timings only: no text, no word id,
no entry or job id (rule 6). A figure that was not measured says so and is never written as zero.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from app.core.config import ConfigError, database_settings
from app.core.db import Database
from app.features.pipeline import focus_read_repo

NOT_MEASURED = "not measured"
NOT_ON_RECORDINGS = "not measurable on recordings"
# A recorded answer has made-up token counts and no latency or thinking, so these say nothing about a real run.
_REAL_ONLY = frozenset(
    (
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "limiter_wait_ms",
        "rate_limited",
        "wall_ms",
        "input_factor",
        "output_per_entry",
        "output_per_issue",
    )
)
_MARKS = ("sorted_at", "first_ai_answer_at", "screened_at", "core_graded_at")
_COLUMNS = (
    "job",
    "entries",
    "issues",
    "calls",
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "estimated_input_tokens",
    "limiter_wait_ms",
    "rate_limited",
    "wall_ms",
)


def shares(total: int | None, parts: int) -> list[int] | None:
    """`total` cut into `parts` whole shares that add up to it, none more than one apart. None stays not measured."""
    if total is None or parts <= 0:
        return None
    each, over = divmod(total, parts)
    return [each + (1 if at < over else 0) for at in range(parts)]


def input_factor(estimated: int | None, billed: int | None) -> float | None:
    """Billed input over estimated input (seventh review D.2); None until both are known."""
    if not estimated or billed is None:
        return None
    return billed / estimated


def _shown(value: Any) -> str:
    if value is None:
        return NOT_MEASURED
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def _spread(total: int | None, parts: int) -> str:
    each = shares(total, parts)
    if each is None:
        return NOT_MEASURED
    return str(each[0]) if each[0] == each[-1] else f"{each[-1]}-{each[0]}"


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return ["| " + " | ".join(cells) + " |" for cells in (head, ["---"] * len(head), *rows)]


def render(marks: Sequence[Mapping[str, Any]], batches: Sequence[Mapping[str, Any]], *, recorded: bool = False) -> str:
    """The two tables of a case. `output_per_entry` and `output_per_issue` are even shares of the batch's output.
    `recorded`: the case was read from recorded answers, so what only a real model call has is not stated."""
    lines = _table(("job", *_MARKS), [[_shown(row[name]) for name in ("job", *_MARKS)] for row in marks])
    lines.append("")
    head = (*_COLUMNS, "input_factor", "output_per_entry", "output_per_issue")
    rows = [
        [
            *(_shown(row[name]) for name in _COLUMNS),
            _shown(input_factor(row["estimated_input_tokens"], row["input_tokens"])),
            _spread(row["output_tokens"], row["entries"]),
            _spread(row["output_tokens"], row["issues"]),
        ]
        for row in batches
    ]
    if recorded:
        rows = [
            [NOT_ON_RECORDINGS if name in _REAL_ONLY else cell for name, cell in zip(head, row, strict=True)]
            for row in rows
        ]
    lines += _table(head, rows)
    return "\n".join(lines)


async def _run(case_id: uuid.UUID, recorded: bool) -> str:
    settings = database_settings(None)
    if not settings.url_direct:
        raise ConfigError("DATABASE_URL_DIRECT is not set")
    database = Database(settings.url_direct, max_size=1)
    await database.open()
    try:
        async with database.job(case_id) as conn:
            return render(*await focus_read_repo.measurements(conn, case_id), recorded=recorded)
    finally:
        await database.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The marks and batch costs of a case's focus screening.")
    parser.add_argument("case_id", type=uuid.UUID)
    parser.add_argument("--recorded", action="store_true", help="the answers were recorded, not a model's")
    args = parser.parse_args(argv)
    print(asyncio.run(_run(args.case_id, args.recorded)))  # noqa: T201 - numbers only
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
