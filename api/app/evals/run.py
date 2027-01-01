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
    """T-11 recall@10 with the cell's embedder (and reranker, if configured) against `links.FLOOR`."""
    from app.core.ai.embed import embedder_from_env
    from app.core.ai.rerank import reranker_from_env
    from app.core.packs import REPO
    from app.evals import links

    expected = REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected"
    source = os.environ if env is None else env
    folders = {"EMBEDDER": "bge-small-en-v1.5-int8", "RERANKER": "ms-marco-minilm-l6-int8"}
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
        result = links.evaluate(embedder_from_env(env), expected, reranker=reranker_from_env(env))
    except ConfigError as problem:
        print(f"make eval --task links needs EMBEDDER (recorded or onnx): {problem}", file=sys.stderr)
        return NEEDS_CLOUD
    scores = [round(r, 2) for r in result.per_question]
    print(f"links recall@{links.K} = {result.recall:.2f} (floor {links.FLOOR:.2f}); per question {scores}")
    return 0 if result.recall >= links.FLOOR else 1


def _recorded(args: argparse.Namespace) -> int:
    """Recall and precision of a recorded run: exit 1 names every measure below its gate."""
    import json

    from app.core.packs import REPO
    from app.evals import recorded_score as rs

    expected = (
        args.expected or REPO / "evals" / "gb-eaw" / "clin-neg-breach" / "general-practice" / "expected" / "facts.json"
    )
    try:
        if args.facts is None:
            raise rs.FactsFileError("--facts FILE is required for --task extraction-recorded")
        pages, found = rs.load_facts(args.facts)
        truth = json.loads(expected.read_text())
        if not isinstance(truth, list):
            raise rs.FactsFileError("the expected facts file must be a list")
        result = rs.score(found, truth)
    except (rs.FactsFileError, OSError, ValueError, KeyError, TypeError) as problem:
        message = problem if isinstance(problem, rs.FactsFileError) else "the expected facts file cannot be read"
        print(f"make eval --task extraction-recorded: {message}", file=sys.stderr)
        return NEEDS_CLOUD
    actions = {k.strip() for k in args.action_kinds.split(",") if k.strip()}
    failed: list[str] = []

    def gate(name: str, value: float, floor: float) -> None:
        status = "ok" if value >= floor else "FAIL"
        print(f"{name} = {value:.3f} (gate {floor:.2f}) {status}")
        if status == "FAIL":
            failed.append(f"{name} {value:.3f} is below {floor:.2f}")

    print(
        f"pages {pages}; found {len(found)}; expected {len(truth)}; "
        f"matched {result.matched}, missed {result.missed}, extra {result.extra}"
    )
    gate("recall", result.recall, args.recall_threshold)
    gate("precision", result.precision, args.threshold)
    for kind, counts in sorted(result.by_kind.items()):
        if counts.matched + counts.missed:
            gate(f"recall.kind.{kind}", counts.recall, args.recall_threshold)
        print(f"precision.kind.{kind} = {counts.precision:.3f} (matched {counts.matched}, extra {counts.extra})")
    for lane, counts in sorted(result.by_lane.items()):
        gate(f"precision.lane.{lane}", counts.precision, args.threshold)
    if actions:
        total = rs.Counts()
        for kind, counts in result.by_kind.items():
            if kind in actions:
                total.matched += counts.matched
                total.missed += counts.missed
        gate("recall.clinical_actions", total.recall, args.recall_threshold)
    else:
        print("recall.clinical_actions: not gated (no --action-kinds given)")
    for line in failed:
        print(f"GATE FAILED: {line}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals.run", description=__doc__)
    parser.add_argument("--threshold", type=_threshold, default=0.95, help="lowest extraction precision allowed")
    parser.add_argument(
        "--task", choices=["extraction", "links", "extraction-live", "extraction-recorded"], default="extraction"
    )
    live = parser.add_argument_group("extraction-live (paid)")
    live.add_argument("--arm", choices=["off", "on"], help="the strict flat form of over-limit schemas")
    live.add_argument("--pages", type=int, default=150, help="synthetic pages in the sample")
    live.add_argument("--max-calls", type=_call_cap, help="no model request is sent past this many, resends included")
    live.add_argument("--first-call-only", action="store_true", help="send one request and report how it was taken")
    live.add_argument("--confirm-paid", action="store_true", help="required: the run costs money")
    live.add_argument("--out", type=Path, help="where the result (counts only) is written")
    live.add_argument("--scratch-dir", type=Path, help="the Supabase folder of the scratch database")
    rec = parser.add_argument_group("extraction-recorded (free, offline)")
    rec.add_argument("--facts", type=Path, help='recorded facts: {"pages": int, "facts": [{page, kind, value, lane}]}')
    rec.add_argument("--expected", type=Path, help="expected facts (default: the general practice bundle's facts.json)")
    rec.add_argument("--recall-threshold", type=_threshold, default=0.90, help="lowest fact recall allowed")
    rec.add_argument("--action-kinds", default="", help="comma-separated kinds that count as clinical actions (pack)")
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
