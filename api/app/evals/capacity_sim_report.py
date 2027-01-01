"""Run the capacity simulation and write `evals/capacity-sim.md` (work package P2d).

cd api && poetry run python -m app.evals.capacity_sim_report
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from app.core.ai.lane_quota import MINUTE
from app.core.packs import REPO
from app.evals import capacity_sim as sim

INPUTS = REPO / "evals" / "capacity" / "synthetic.yaml"
OUTPUT = REPO / "evals" / "capacity-sim.md"
SOURCES = ("measured", "modelled", "synthetic")
HEADLINE = "Synthetic service times: not evidence that a target is met"
SIZES = (1_000, 4_000)
CONCURRENT = ((5, 4_000),)
MAX_PROCESSES = 4
# The limit the report is written for, then the two more careful ones (see capacity_sim.py).
MAIN, STRICT, WORST = "reservation", "settled", "max_tokens"
NO_LIMIT = 10**12


def _no_quota(values: dict[str, Any]) -> None:
    for lane in values["lanes"].values():
        lane.update(tpm=NO_LIMIT, rpm=NO_LIMIT)


def _no_concurrency_cap(values: dict[str, Any]) -> None:
    for lane in values["lanes"].values():
        lane["concurrency"] = NO_LIMIT


def _no_cut_off(values: dict[str, Any]) -> None:
    for lane in values["lanes"].values():
        lane["truncation_rate"] = 0.0


def _faster_generation(values: dict[str, Any]) -> None:
    for lane in values["lanes"].values():
        lane["service_samples"] = [[first, rate * 2] for first, rate in lane["service_samples"]]


def _faster_ocr(values: dict[str, Any]) -> None:
    clock = values["clock"]
    clock["ocr_latency_samples_s"] = [seconds / 2 for seconds in clock["ocr_latency_samples_s"]]
    clock["ocr_submit_per_s"] *= 2


# (the column's label, what is named if it binds, what it changes). `_binding` reads them in this order.
RELIEFS: tuple[tuple[str, str, Callable[[dict[str, Any]], None]], ...] = (
    ("no minute quota or request limit", "the minute quota or request limit", _no_quota),
    ("no concurrency cap", "the concurrency cap", _no_concurrency_cap),
    ("no answer cut off", "cut-off answers", _no_cut_off),
    ("generation twice as fast", "generation speed", _faster_generation),
    ("OCR twice as fast", "OCR", _faster_ocr),
)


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


def _settled_peak(calls: Sequence[sim.Call]) -> int:
    """The most tokens settled within any 60 s, by the time each call ended."""
    window: deque[sim.Call] = deque()
    total = peak = 0
    for call in sorted(calls, key=lambda c: c.ended_s):
        window.append(call)
        total += call.settled
        while window[0].ended_s + MINUTE <= call.ended_s:
            total -= window.popleft().settled
        peak = max(peak, total)
    return peak


# (values, pages, bundles, runs, the small bundle behind)
Job = tuple[Mapping[str, Any], int, int, int, tuple[int, float] | None]


def _case(job: Job) -> dict[str, Any]:
    values, pages, bundles, runs, behind = job
    results = []
    peaks = dict.fromkeys(sim.LANES, 0)
    for seed in range(runs):
        result = sim.simulate(values, pages=pages, seed=seed, bundles=bundles, behind=behind)
        for name in sim.LANES:
            peaks[name] = max(peaks[name], _settled_peak([c for c in result.calls if c.lane == name]))
        result.calls = []  # not needed again, and large
        results.append(result)
    completion = [time for r in results for time in r.completion_s]
    row: dict[str, Any] = {
        "name": f"{pages:,} pages" if bundles == 1 else f"{bundles} bundles of {pages:,} pages",
        "completion": [percentile(completion, share) for share in (50, 90, 95, 99)],
        # The bundle uploaded last: the small one, when there is one behind.
        "last": percentile([r.completion_s[-1] for r in results], 95),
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
            "full": sum(s.full for s in stats) / runs,
            "truncations": sum(s.truncations for s in stats) / runs,
            "retries": sum(s.retries for s in stats) / runs,
            "settled_share": peaks[name] / values["lanes"][name]["tpm"],
            "concurrency": values["lanes"][name]["concurrency"],
        }
    return row


def _changed(values: Mapping[str, Any], change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    changed = copy.deepcopy(dict(values))
    change(changed)
    return changed


def _cut_off_shape(values: Mapping[str, Any], share: float, group_pages: int) -> dict[str, Any]:
    changed = copy.deepcopy(dict(values))
    for lane in changed["lanes"].values():
        lane.update(truncation_fits_split_share=share, truncation_fits_group_pages=group_pages)
    return changed


def _run(jobs: Mapping[str, Job], workers: int) -> dict[str, dict[str, Any]]:
    """Each distinct case once, across processes; a case's result depends only on its own inputs and seeds."""
    if workers <= 1:
        return {key: _case(job) for key, job in jobs.items()}
    largest_first = sorted(jobs, key=lambda key: -(jobs[key][1] * jobs[key][2]))
    with ProcessPoolExecutor(max_workers=min(workers, MAX_PROCESSES)) as pool:
        return dict(zip(largest_first, pool.map(_case, [jobs[key] for key in largest_first]), strict=True))


def _verdict(value: float, limit: float, strict: bool) -> str:
    inside = value < limit if strict else value <= limit
    return "inside" if inside else "outside"


def _binding(base: float, relieved: Sequence[float], noise_s: float) -> str:
    gains = [base - after for after in relieved]
    best = max(range(len(gains)), key=gains.__getitem__)
    if gains[best] < noise_s:
        return f"none of these alone (no relief takes {noise_s:.0f} s off)"
    return f"{RELIEFS[best][1]} ({gains[best]:.0f} s)"


def render(
    values: Mapping[str, Any],
    *,
    runs: int | None = None,
    sizes: Sequence[int] = SIZES,
    concurrent: Sequence[tuple[int, int]] = CONCURRENT,
    sources: Sequence[tuple[str, Any, str]] = (),
    workers: int | None = None,
) -> str:
    large = values["runs_large"] if runs is None else runs
    runs = values["runs"] if runs is None else runs
    noise_s, vary = values["noise_s"], values["sensitivity"]
    gates = values["gates"]
    small = values["small_bundle"]
    cases = [(pages, 1) for pages in sizes] + [(pages, bundles) for bundles, pages in concurrent]
    jobs: dict[str, Job] = {}

    def job(inputs: Mapping[str, Any], pages: int, bundles: int = 1, behind: tuple[int, float] | None = None) -> str:
        key = json.dumps([inputs, pages, bundles, behind], sort_keys=True)
        total = pages * bundles + (behind[0] if behind else 0)
        jobs[key] = (inputs, pages, bundles, large if total > sizes[0] else runs, behind)
        return key

    plans = []
    for scenario in values["scenarios"]:
        base = copy.deepcopy(dict(values))
        base["limiter_hold"] = MAIN
        for lane in sim.LANES:
            base["lanes"][lane]["tpm"] = scenario[f"{lane}_tpm"]
        plan: dict[str, Any] = {"scenario": scenario}
        plan["main"] = [job(base, *case) for case in cases]
        plan["strict"] = [job({**base, "limiter_hold": STRICT}, *case) for case in cases]
        plan["worst"] = [job({**base, "limiter_hold": WORST}, *case) for case in cases]
        plan["reliefs"] = [[job(_changed(base, change), *case) for *_, change in RELIEFS] for case in cases]
        alone = _cut_off_shape(base, 1.0, 1)  # a milder form of the assumption the binding table rests on
        plan["fit_alone"] = [
            (job(alone, *case), [job(_changed(alone, change), *case) for *_, change in RELIEFS]) for case in cases
        ]
        shapes = [("endless", base)]
        shapes += [
            (
                "long pages fit alone" if size == 1 else f"long pages fit in 1-{size} pages",
                _cut_off_shape(base, 1.0, size),
            )
            for size in vary["fits_group_pages"]
        ]
        shapes.append(("none cut off", _changed(base, _no_cut_off)))
        plan["shapes"] = [(label, job(inputs, sizes[0])) for label, inputs in shapes]
        plan["truncation"] = []
        for rate in vary["truncation_rates"]:
            changed = copy.deepcopy(base)
            for lane in sim.LANES:
                changed["lanes"][lane]["truncation_rate"] = rate
            plan["truncation"].append((rate, job(changed, sizes[0])))
        plan["per_call"] = [
            (size, job({**base, "batching": {**base["batching"], "pages_per_call": size}}, sizes[0]))
            for size in vary["pages_per_call"]
        ]
        plan["alone"] = job(base, small["pages"])
        plan["behind"] = job(base, sizes[-1], 1, (small["pages"], small["after_s"]))
        plans.append(plan)
    done = _run(jobs, min(MAX_PROCESSES, os.cpu_count() or 1) if workers is None else workers)

    lines = [
        HEADLINE,
        "",
        "# Capacity simulation of the pipeline's clock",
        "",
        "Written by `python -m app.evals.capacity_sim_report` from `evals/capacity/synthetic.yaml`; do not edit.",
        f"Every figure is modelled, from {runs} seeded runs per case up to {sizes[0]:,} pages in all and {large} for "
        "larger ones. Every service time, rate and share is made up.",
        "Lane quotas are scenarios, not known AWS limits.",
        "It has not been checked against a timed run, so no figure here sizes a limiter, a pool or a quota request.",
        "",
        "Unless a column says otherwise, the limiter is the one in `app/core/ai/lane_quota.py`: an open call counts",
        "its reservation until it ends, then what it settled at for 60 s. That lets the settled tokens of a minute",
        "pass the quota (see the lane tables).",
    ]
    for plan in plans:
        scenario = plan["scenario"]
        rows = [done[key] for key in plan["main"]]
        quotas = f"lane 1 {scenario['lane1_tpm']:,}, lane 2 {scenario['lane2_tpm']:,} weighted tokens a minute"
        lines += ["", f"## Scenario: {scenario['name']} ({quotas})", "", "### B9 latency gates (modelled)", ""]
        lines += ["| Case | Gate | Modelled P95 | Verdict |", "|---|---|---|---|"]
        for row in rows:
            limit, seen = gates["visible_p95_s"], row["visible"]
            lines.append(
                f"| {row['name']} | Pages visible, P95 at or under {limit} s | {seen:.0f} s "
                f"| {_verdict(seen, limit, strict=False)} |"
            )
            limit, checked = gates["complete_p95_s"], row["completion"][2]
            verdict = _verdict(checked, limit, strict=True)
            if row["failed"]:
                verdict += f", but {row['failed']:.2f} pages a run were given up unchecked"
            lines.append(f"| {row['name']} | All pages checked, P95 under {limit} s | {checked:.0f} s | {verdict} |")

        lines += ["", "### What binds all pages checked (P95 in seconds with one limit lifted)", ""]
        lines += [
            f"These rows assume {values['lanes']['lane1']['truncation_fits_split_share']:.0%} of lane 1's long pages "
            "fit once their group is split; the rest fill the cap however small the group (only a lone page under "
            "the wider cap can fit). The last column runs a milder case, where every long page fits once it is "
            "alone. Nothing measured says which is nearer.",
            "",
            f"| Case | As it is | {' | '.join(label for label, *_ in RELIEFS)} | Binding as assumed "
            "| Binding if long pages fit alone |",
            "|---|" + "---|" * (len(RELIEFS) + 3),
        ]
        for row, keys, (alone_key, alone_keys) in zip(rows, plan["reliefs"], plan["fit_alone"], strict=True):
            relieved = [done[key]["completion"][2] for key in keys]
            base_p95, alone_p95 = row["completion"][2], done[alone_key]["completion"][2]
            alone_binding = _binding(alone_p95, [done[key]["completion"][2] for key in alone_keys], noise_s)
            lines.append(
                f"| {row['name']} | {base_p95:.0f} | {' | '.join(f'{t:.0f}' for t in relieved)} "
                f"| {_binding(base_p95, relieved, noise_s)} | {alone_binding}, from {alone_p95:.0f} s |"
            )

        lines += ["", "### The bundle's clock (seconds)", ""]
        lines += [
            "| Case | Complete P50 | P90 | P95 | P99 (slowest run where there are under 100) | First page P95 "
            "| First page checked P95 "
            "| Pages visible P95, scanner cold "
            f"| Pages unfinished at {values['deadline_s']} s (mean) | Model cost per 1,000 pages "
            "| Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |",
            "|---|" + "---|" * 11,
        ]
        for row, strict, worst in zip(rows, plan["strict"], plan["worst"], strict=True):
            times = " | ".join(f"{t:.0f}" for t in row["completion"])
            cost = "Cost left out: no price" if row["cost"] is None else f"US${row['cost']:.2f}"
            cold = row["visible"] + values["clock"]["clamd_cold_wake_s"]
            lines.append(
                f"| {row['name']} | {times} | {row['first_page']:.0f} | {row['first_checked']:.0f} | {cold:.0f} "
                f"| {row['unfinished']:.1f} | {cost} | {done[strict]['completion'][2]:.0f} "
                f"| {done[worst]['completion'][2]:.0f} |"
            )

        lines += ["", "### The lanes", ""]
        lines += [
            "| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) "
            "| Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) "
            "| Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |",
            "|---|" + "---|" * 9,
        ]
        capped = []
        for row, strict in zip(rows, plan["strict"], strict=True):
            for name, lane in row["lanes"].items():
                strict_share = done[strict]["lanes"][name]["settled_share"]
                lines.append(
                    f"| {row['name']} | {name} | {lane['wait50']:.0f} / {lane['wait95']:.0f} | {lane['in_flight']} "
                    f"| {lane['reserved']:,} | {lane['throttles']:.0f} | {lane['full']:.0f} "
                    f"| {lane['settled_share']:.0%} (never passing: {strict_share:.0%}) "
                    f"| {lane['truncations']:.1f} | {lane['retries']:.1f} |"
                )
                if lane["full"]:
                    capped.append(f"{row['name']}, {name} ({lane['concurrency']:,} calls)")
        if capped:
            lines += [
                "",
                f"The synthetic concurrency cap, not only the quota, holds calls back in: {'; '.join(capped)}.",
            ]

        lines += ["", f"### What a cut-off answer is, at {sizes[0]:,} pages (complete, seconds)", ""]
        lines += ["| Cut-off answers | P50 | P95 | Pages given up (mean) | Gate |", "|---|---|---|---|---|"]
        for label, key in plan["shapes"]:
            row = done[key]
            checked = row["completion"][2]
            verdict = _verdict(checked, gates["complete_p95_s"], strict=True)
            lines.append(f"| {label} | {row['completion'][0]:.0f} | {checked:.0f} | {row['failed']:.2f} | {verdict} |")
        if all(done[key]["completion"][2] >= gates["complete_p95_s"] for _, key in plan["shapes"]):
            lines += ["", f"Every one of these misses the {gates['complete_p95_s']} s gate."]

        lines += ["", f"### Sensitivity at {sizes[0]:,} pages (complete, seconds)", ""]
        lines += ["| Changed | P50 | P95 | Pages given up (mean) |", "|---|---|---|---|"]
        varied = [(f"Truncation rate {rate} a page", key) for rate, key in plan["truncation"]]
        varied += [(f"Pages per call {size}", key) for size, key in plan["per_call"]]
        for label, key in varied:
            row = done[key]
            lines.append(f"| {label} | {row['completion'][0]:.0f} | {row['completion'][2]:.0f} | {row['failed']:.2f} |")

        after = f"{small['after_s']:.0f} s after a {sizes[-1]:,}-page one"
        lines += ["", f"### Small bundle behind a large one ({small['pages']:,} pages, uploaded {after})", ""]
        lines += ["| Small bundle | Complete P95 from its own upload (s) |", "|---|---|"]
        lines += [
            f"| Alone | {done[plan['alone']]['last']:.0f} |",
            f"| Behind the large one | {done[plan['behind']]['last']:.0f} |",
        ]
    lines += [
        "",
        "## How to read it",
        "",
        "- Each lane is one queue, first come, first served, across bundles. A retry, half of a cut-off call, a "
        "sweep question and a lane 2 call all join the back, so a small bundle waits behind a large one. This is the "
        "simulation's policy, not a decision about the product's.",
        "- What binds: each limit is lifted on its own and the P95 run again. Two limits close together can each "
        "look small, because the other then holds.",
        "- Draws are keyed on pages and calls, but which pages share a lane 2 or split call depends on timing. "
        f"A P95 over a rare long tail also moves with the seeds, by up to about {noise_s} s here: differences of "
        "that size between columns, rows or scenarios are noise, including a run that is slower with more quota.",
        "- A page runs long at the truncation rate, so a longer answer is cut off more often. A page that fits once "
        "split is answered with a full batch cap of tokens. A cut-off group is "
        "split in half and each half asked in turn; a lone page is asked once with the wider cap; a lane 1 page "
        "still cut off goes to lane 2, and a lane 2 page is given up.",
        "- A failed call gives its tokens back to the quota and its input is still in the cost; a cut-off one "
        "settles at all of its cap.",
        "- A throttle is a call held back by the minute quota or request limit, counted once per call.",
        "- Most settled in 60 s is the worst run's, by the time each call ended. Over 100% means the provider "
        "would be admitting nothing new until it fell.",
        "- Each sweep question is its own call for one page. A QA re-run adds load and is not waited for.",
        "- Peak reservation is input plus `max_tokens`, unweighted, over calls in flight.",
        "- Queue wait runs from a call being formed to its admission; waiting to fill a batch is not in it.",
        "- Pages visible is when a bundle's last page is rendered, with the virus scanner warm. Its spread comes "
        "from the made-up scan and render samples.",
        "- Pages visible with the scanner cold adds the whole wake allowance, as if the upload gave the scanner no "
        "head start. It is arithmetic on that allowance; the real wake time is unmeasured.",
        "- Workers each scan and split one bundle at a time and share one render rate.",
        "- Cost is model calls only: no OCR, storage or compute.",
        "- Not modelled: tokens per day, burst and in-flight token limits, lane 3, the lane 0 skip (taken as 0), "
        "polling limits, a second ask for a refused or thin page, escalation of a lane 1 call that failed after its "
        "retries, recorded OCR arrivals (synthetic latencies stand in).",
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
