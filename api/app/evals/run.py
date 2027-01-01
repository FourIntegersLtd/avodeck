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


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals.run", description=__doc__)
    parser.add_argument("--threshold", type=_threshold, default=0.95, help="lowest extraction precision allowed")
    parser.add_argument(
        "--task", choices=["extraction", "links", "extraction-live", "focus-benchmark"], default="extraction"
    )
    live = parser.add_argument_group("extraction-live (paid)")
    live.add_argument("--arm", choices=["off", "on"], help="the strict flat form of over-limit schemas")
    live.add_argument("--pages", type=int, default=150, help="synthetic pages in the sample")
    live.add_argument("--max-calls", type=_call_cap, help="no model request is sent past this many, resends included")
    live.add_argument("--first-call-only", action="store_true", help="send one request and report how it was taken")
    live.add_argument("--confirm-paid", action="store_true", help="required: the run costs money")
    live.add_argument("--out", type=Path, help="where the result (counts only) is written")
    live.add_argument("--scratch-dir", type=Path, help="the Supabase folder of the scratch database")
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
