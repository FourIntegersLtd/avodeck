"""`make eval`: run the real models against the synthetic bundles in `evals/` and fail if extraction
precision falls below `--threshold` (architecture 6, api/AGENTS.md).

The live Bedrock and Azure clients arrive with the cloud cell. Until the cell config names them,
the run stops with exit 2 and says it needs cloud accounts. It prints counts only, never bundle text
(rule 6).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from app.core.config import ConfigError, cell_settings

NEEDS_CLOUD = 2


def _threshold(value: str) -> float:
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise argparse.ArgumentTypeError("the threshold is a share between 0 and 1")
    return number


def _call_cap(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("--max-calls must be 1 or more")
    return number


def _links(env: Mapping[str, str] | None) -> int:
    """T-11 recall@10 with the cell's embedder against `links.FLOOR`."""
    from app.core.ai.embed import embedder_from_env
    from app.core.packs import REPO
    from app.evals import links

    expected = REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected"
    source = os.environ if env is None else env
    folders = {"EMBEDDER": "bge-small-en-v1.5-int8"}
    models_dir = Path(source.get("MODELS_DIR", "/opt/models"))
    absent = [
        f"{folder}/{name}"
        for setting, folder in folders.items()
        if source.get(setting, "").strip() == "onnx"
        for name in ("model_quantized.onnx", "tokenizer.json")
        if not (models_dir / folder / name).is_file() or (models_dir / folder / name).stat().st_size == 0
    ]
    if absent:
        print(
            f"make eval --task links needs the model files in MODELS_DIR (scripts/fetch_models.py): missing {absent}",
            file=sys.stderr,
        )
        return NEEDS_CLOUD
    try:
        result = links.evaluate(embedder_from_env(env), expected)
    except ConfigError as problem:
        print(f"make eval --task links needs EMBEDDER (recorded or onnx): {problem}", file=sys.stderr)
        return NEEDS_CLOUD
    scores = [round(r, 2) for r in result.per_question]
    print(f"links recall@{links.K} = {result.recall:.2f} (floor {links.FLOOR:.2f}); per question {scores}")
    return 0 if result.recall >= links.FLOOR else 1


def _kinds(value: str) -> set[str]:
    return {k.strip() for k in value.split(",") if k.strip()}


def _recorded(args: argparse.Namespace) -> int:
    """Recall and precision of a recorded run: exit 1 names every measure below its gate."""
    from app.core.packs import REPO
    from app.evals import recorded_score as rs

    expected = (
        args.expected or REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected" / "facts.json"
    )
    try:
        if args.facts is None:
            raise rs.FactsFileError("--facts FILE is required for --task extraction-recorded")
        pages, found = rs.load_facts(args.facts)
        truth = rs.load_expected(expected)
        gated, actions = _kinds(args.gate_kinds), _kinds(args.action_kinds)
        if unknown := (gated | actions) - {str(t["kind"]) for t in truth}:
            raise rs.FactsFileError(f"no expected facts of kind {', '.join(sorted(unknown))}")
    except rs.FactsFileError as problem:
        print(f"make eval --task extraction-recorded: {problem}", file=sys.stderr)
        return NEEDS_CLOUD
    result = rs.score(found, truth)
    failed: list[str] = []

    def gate(name: str, value: float, floor: float, part: int, whole: int) -> None:
        ok = value >= floor
        print(f"{name} = {value:.3f} ({part} of {whole}, gate {floor:.2f}) {'ok' if ok else 'FAIL'}")
        if not ok:
            failed.append(f"{name} {value:.3f} ({part} of {whole}) is below {floor:.2f}")

    def gate_recall(name: str, counts: rs.Counts) -> None:
        gate(name, counts.recall, args.recall_threshold, counts.matched, counts.matched + counts.missed)

    def gate_precision(name: str, counts: rs.Counts) -> None:
        gate(name, counts.precision, args.threshold, counts.matched, counts.matched + counts.extra)

    print(
        f"pages {pages}; found {len(found)}; expected {len(truth)}; "
        f"matched {result.matched}, missed {result.missed}, extra {result.extra}"
    )
    gate_recall("recall", result)
    gate_precision("precision", result)
    for kind, counts in sorted(result.by_kind.items()):
        if wanted := counts.matched + counts.missed:
            if kind in gated or not gated:
                gate_recall(f"recall.kind.{kind}", counts)
            else:
                print(f"recall.kind.{kind} = {counts.recall:.3f} ({counts.matched} of {wanted}, not gated)")
        print(f"precision.kind.{kind} = {counts.precision:.3f} (matched {counts.matched}, extra {counts.extra})")
    for lane, counts in sorted(result.by_lane.items()):
        gate_precision(f"precision.lane.{lane}", counts)
    if actions:
        total = rs.Counts()
        for kind, counts in result.by_kind.items():
            if kind in actions:
                total.matched += counts.matched
                total.missed += counts.missed
        gate_recall("recall.clinical_actions", total)
    else:
        print("recall.clinical_actions: not gated (no --action-kinds given)")
    for line in failed:
        print(f"GATE FAILED: {line}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals.run", description=__doc__)
    parser.add_argument("--threshold", type=_threshold, default=0.95, help="lowest extraction precision allowed")
    parser.add_argument(
        "--task",
        choices=["extraction", "links", "extraction-live", "extraction-recorded", "lanes-live", "focus-benchmark"],
        default="extraction",
    )
    live = parser.add_argument_group("extraction-live (paid)")
    live.add_argument("--arm", choices=["off", "on"], help="the strict flat form of over-limit schemas")
    live.add_argument("--pages", type=int, default=150, help="synthetic pages in the sample")
    live.add_argument("--max-calls", type=_call_cap, help="no model request is sent past this many, resends included")
    live.add_argument("--first-call-only", action="store_true", help="send one request and report how it was taken")
    live.add_argument("--confirm-paid", action="store_true", help="required: the run costs money")
    live.add_argument("--out", type=Path, help="where the result (counts only) is written")
    live.add_argument("--scratch-dir", type=Path, help="the Supabase folder of the scratch database")
    lane = parser.add_argument_group("lanes-live (paid, or --recorded); also --confirm-paid, --out, --scratch-dir")
    lane.add_argument("--recorded", action="store_true", help="answer from recordings; never reaches the network")
    lane.add_argument("--max-pounds", type=float, help="no request is sent that could take the spend past this")
    lane.add_argument("--pipeline", choices=["v4", "old"], default="v4", help="old: both pipeline switches off")
    lane.add_argument("--sample-pages", type=int, help="the fixed sample of this many pages (default: every page)")
    lane.add_argument("--replay", type=Path, help="with --recorded: answer from this saved run, e.g. to tune")
    lane.add_argument("--resume", type=Path, help="a stopped run to carry on: only what it never got is paid for")
    rec = parser.add_argument_group("extraction-recorded (free, offline)")
    rec.add_argument("--facts", type=Path, help='recorded facts: {"pages": int, "facts": [{page, kind, value, lane}]}')
    rec.add_argument("--expected", type=Path, help="expected facts (default: the general practice bundle's facts.json)")
    rec.add_argument("--recall-threshold", type=_threshold, default=0.90, help="lowest fact recall allowed")
    rec.add_argument("--gate-kinds", default="", help="comma-separated kinds gated on recall (default: every kind)")
    rec.add_argument("--action-kinds", default="", help="comma-separated kinds that count as clinical actions (pack)")
    from app.evals import focus_benchmark

    focus_benchmark.add_arguments(parser.add_argument_group("focus-benchmark (paid)"))
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("FIRST", "SECOND"), help="compare two results")
    args = parser.parse_args(argv)
    if args.compare:
        from app.evals.extraction_live import compare_command

        return compare_command(*args.compare)
    if args.task == "extraction-live":
        from app.evals import extraction_live

        return extraction_live.command(args, env)
    if args.task == "extraction-recorded":
        return _recorded(args)
    if args.task == "lanes-live":
        from app.evals import lanes_live

        return lanes_live.command(args, env)
    if args.task == "focus-benchmark":
        return focus_benchmark.command(args, env)
    if args.task == "links":
        return _links(env)
    try:
        cell_settings(env)
    except ConfigError as missing:
        print(
            f"make eval needs cloud accounts: the cell config is incomplete ({type(missing).__name__}).",
            file=sys.stderr,
        )
        return NEEDS_CLOUD
    print("make eval needs cloud accounts: the live model and reading clients are not configured yet.", file=sys.stderr)
    # Once the real per-page extraction run lands here, it must also fail when
    # app.evals.silent_empty.find_silent_empty_pages(rows).count is above 0 and print only the
    # page numbers (never page text, rule 6).
    return NEEDS_CLOUD


if __name__ == "__main__":
    sys.exit(main())
