"""Run the capacity simulation and write `evals/capacity-sim.md` (work package P2d).

cd api && poetry run python -m app.evals.capacity_sim_report
"""

from __future__ import annotations

import argparse
import copy
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from app.core.packs import REPO
from app.evals import capacity_sim as sim

INPUTS = REPO / "evals" / "capacity" / "synthetic.yaml"
OUTPUT = REPO / "evals" / "capacity-sim.md"
SOURCES = ("measured", "modelled", "synthetic")
HEADLINE = "Synthetic service times: not evidence that a target is met"
SIZES = (1_000, 4_000)
CONCURRENT = ((5, 4_000),)


def _values(node: Any, path: str, sources: list[tuple[str, Any, str]]) -> Any:
    if isinstance(node, dict) and "value" in node:
        if node.get("source") not in SOURCES:
            raise ValueError(f"{path}: source must be one of {', '.join(SOURCES)}")
        sources.append((path, node["value"], node["source"]))
        return node["value"]
    if isinstance(node, dict):
        return {key: _values(value, f"{path}.{key}" if path else key, sources) for key, value in node.items()}
    if isinstance(node, list):
        return [_values(value, f"{path}[{index}]", sources) for index, value in enumerate(node)]
    raise ValueError(f"{path}: every input is a {{value, source}} pair")


def load_inputs(path: Path, sources: list[tuple[str, Any, str]] | None = None) -> dict[str, Any]:
    """The input file with every `{value, source}` pair replaced by its value."""
    loaded: dict[str, Any] = _values(yaml.safe_load(path.read_text()), "", [] if sources is None else sources)
    return loaded


def percentile(samples: Sequence[float], share: int) -> float:
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(share / 100 * len(ordered)) - 1)] if ordered else 0.0


def _cost(values: Mapping[str, Any], results: Sequence[sim.Result]) -> float | None:
    """Model spend in US dollars per 1,000 pages, or None when a price is not in the inputs."""
    total = 0.0
    for name in sim.LANES:
        lane = values["lanes"][name]
        prices = lane.get("price_input_usd_per_million"), lane.get("price_output_usd_per_million")
        if prices[0] is None or prices[1] is None:
            return None
        for result in results:
            stats = result.lanes[name]
            total += (stats.input_tokens * prices[0] + stats.output_tokens * prices[1]) / 1_000_000
    return total / sum(result.pages for result in results) * 1_000


def _case(values: Mapping[str, Any], pages: int, bundles: int, runs: int) -> dict[str, Any]:
    results = [sim.simulate(values, pages=pages, seed=seed, bundles=bundles) for seed in range(runs)]
    completion = [time for r in results for time in r.completion_s]
    row: dict[str, Any] = {
        "name": f"{pages:,} pages" if bundles == 1 else f"{bundles} bundles of {pages:,} pages",
        "completion": [percentile(completion, share) for share in (50, 90, 95, 99)],
        "first_page": percentile([t for r in results for t in r.first_page_s], 95),
        "visible": percentile([t for r in results for t in r.visible_s], 95),
        "first_checked": percentile([t for r in results for t in r.first_checked_s], 95),
        "unfinished": sum(r.unfinished_at_deadline for r in results) / runs,
        "failed": sum(r.pages_failed for r in results) / runs,
        "cost": _cost(values, results),
        "lanes": {},
    }
    for name in sim.LANES:
        stats = [r.lanes[name] for r in results]
        waits = [wait for s in stats for wait in s.waits]
        row["lanes"][name] = {
            "wait50": percentile(waits, 50),
            "wait95": percentile(waits, 95),
            "in_flight": max(s.peak_in_flight for s in stats),
            "reserved": max(s.peak_reserved for s in stats),
            "throttles": sum(s.throttles for s in stats) / runs,
            "retries": sum(s.retries for s in stats) / runs,
        }
    return row


def _verdict(value: float, limit: float, strict: bool) -> str:
    inside = value < limit if strict else value <= limit
    return "inside" if inside else "outside"


def render(
    values: Mapping[str, Any],
    *,
    runs: int | None = None,
    sizes: Sequence[int] = SIZES,
    concurrent: Sequence[tuple[int, int]] = CONCURRENT,
    sources: Sequence[tuple[str, Any, str]] = (),
) -> str:
    runs = values["runs"] if runs is None else runs
    gates = values["gates"]
    lines = [
        HEADLINE,
        "",
        "# Capacity simulation of the pipeline's clock",
        "",
        "Written by `python -m app.evals.capacity_sim_report` from `evals/capacity/synthetic.yaml`; do not edit.",
        f"Every figure is modelled, from {runs} seeded runs per case. Lane quotas are scenarios, not known AWS limits.",
        "It has not been checked against a timed run, so no figure here sizes a limiter, a pool or a quota request.",
    ]
    for scenario in values["scenarios"]:
        case_values = copy.deepcopy(dict(values))
        for lane in sim.LANES:
            case_values["lanes"][lane]["tpm"] = scenario[f"{lane}_tpm"]
        cases = [(pages, 1) for pages in sizes] + [(pages, bundles) for bundles, pages in concurrent]
        rows = [_case(case_values, pages, bundles, runs) for pages, bundles in cases]
        worst = {**case_values, "limiter_hold": "max_tokens"}
        held = [_case(worst, pages, bundles, runs)["completion"][2] for pages, bundles in cases]
        quotas = f"lane 1 {scenario['lane1_tpm']:,}, lane 2 {scenario['lane2_tpm']:,} weighted tokens a minute"
        lines += ["", f"## Scenario: {scenario['name']} ({quotas})", "", "### B9 latency gates (modelled)", ""]
        lines += ["| Case | Gate | Modelled P95 | Verdict |", "|---|---|---|---|"]
        for (_, bundles), row in zip(cases, rows, strict=True):
            if bundles == 1:
                limit, seen = gates["visible_p95_s"], row["visible"]
                lines.append(
                    f"| {row['name']} | Pages visible, P95 at or under {limit} s | {seen:.0f} s "
                    f"| {_verdict(seen, limit, strict=False)} |"
                )
            limit, done = gates["complete_p95_s"], row["completion"][2]
            verdict = _verdict(done, limit, strict=True)
            if row["failed"]:
                verdict += f", but {row['failed']:.2f} pages a run were given up unchecked"
            lines.append(f"| {row['name']} | All pages checked, P95 under {limit} s | {done:.0f} s | {verdict} |")
        lines += ["", "### The bundle's clock (seconds)", ""]
        lines += [
            "| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 "
            f"| Pages unfinished at {values['deadline_s']} s (mean) | Model cost per 1,000 pages "
            "| Complete P95 if the limiter holds `max_tokens` |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for row, worst_p95 in zip(rows, held, strict=True):
            times = " | ".join(f"{t:.0f}" for t in row["completion"])
            cost = "Cost left out: no price" if row["cost"] is None else f"US${row['cost']:.2f}"
            lines.append(
                f"| {row['name']} | {times} | {row['first_page']:.0f} | {row['first_checked']:.0f} "
                f"| {row['unfinished']:.1f} | {cost} | {worst_p95:.0f} |"
            )
        lines += ["", "### The lanes", ""]
        lines += [
            "| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) "
            "| Throttles (mean) | Retries (mean) |",
            "|---|---|---|---|---|---|---|",
        ]
        for row in rows:
            for name, lane in row["lanes"].items():
                lines.append(
                    f"| {row['name']} | {name} | {lane['wait50']:.0f} / {lane['wait95']:.0f} | {lane['in_flight']} "
                    f"| {lane['reserved']:,} | {lane['throttles']:.0f} | {lane['retries']:.1f} |"
                )
    lines += [
        "",
        "## How to read it",
        "",
        "- A throttle is a call held back by the minute quota or request limit, counted once per call.",
        "- The limiter never passes the minute quota. Except in the last column of the clock table, it is the best "
        "case: it counts each call at what it will settle at, as if it knew every answer's length. The last column "
        "counts it at the most it could settle at until it ends.",
        "- A failed call is charged its input only; a truncated one is charged all of `max_tokens`.",
        "- Each sweep question is its own call for one page. A QA re-run adds load and is not waited for.",
        "- Peak reservation is input plus `max_tokens`, unweighted, over calls in flight.",
        "- Queue wait runs from a call being formed to its admission; waiting to fill a batch is not in it.",
        "- Pages visible is when the last page is rendered.",
        "- Cost is model calls only: no OCR, storage or compute.",
        "- Not modelled: tokens per day, burst limits beyond the minute window, lane 3, the lane 0 skip "
        "(taken as 0), polling limits, recorded OCR arrivals (synthetic latencies stand in).",
    ]
    if sources:
        lines += ["", "## Inputs", "", "| Input | Value | Source |", "|---|---|---|"]
        lines += [f"| {path} | {value} | {source} |" for path, value, source in sources]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=INPUTS)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--runs", type=int, help="runs per case (default: from the input file)")
    args = parser.parse_args(argv)
    sources: list[tuple[str, Any, str]] = []
    values = load_inputs(args.inputs, sources)
    args.out.write_text(render(values, runs=args.runs, sources=sources))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
