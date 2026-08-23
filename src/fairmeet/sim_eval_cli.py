"""Command-line entry point for the offline Sim-1K benchmark."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluation.runner import run_sim_benchmark
from .evaluation.sim_adapter import (
    DEFAULT_SPLITS,
    SimDatasetError,
    export_visible_contexts,
)
from .evaluation.predictions import PredictionSchemaError


DEFAULT_DATASET = Path("data/sim/fairmeet-sim-1k-v0")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export visible Sim-1K contexts or score a strict prediction JSONL file"
    )
    parser.add_argument(
        "dataset",
        nargs="?",
        type=Path,
        default=DEFAULT_DATASET,
        help="Sim-1K directory or one JSONL split (default: data/sim/fairmeet-sim-1k-v0)",
    )
    parser.add_argument(
        "--split",
        dest="splits",
        action="append",
        choices=DEFAULT_SPLITS,
        help="split to evaluate; repeat for multiple splits (default: all)",
    )
    parser.add_argument(
        "--export-visible",
        type=Path,
        metavar="PATH",
        help="write opaque label-free visible JSONL to PATH",
    )
    parser.add_argument(
        "--mapping",
        type=Path,
        metavar="PATH",
        help="private request-token mapping for export or prediction scoring",
    )
    parser.add_argument(
        "--run-salt",
        "--token-salt",
        dest="run_salt",
        metavar="SALT",
        help="explicit salt for reproducible opaque tokens/order (keep private)",
    )
    parser.add_argument(
        "--predictions",
        "--prediction-file",
        dest="predictions",
        type=Path,
        metavar="PATH",
        help="score strict executor predictions from PATH",
    )
    args = parser.parse_args(argv)
    splits = tuple(args.splits) if args.splits else DEFAULT_SPLITS
    try:
        if args.mapping is not None and args.export_visible is None and args.predictions is None:
            raise ValueError("--mapping requires --export-visible or --predictions")
        if (args.export_visible is not None or args.predictions is not None) and args.mapping is None:
            raise ValueError("--mapping is required for export-visible and prediction scoring")
        exported = None
        if args.export_visible is not None:
            exported = export_visible_contexts(
                str(args.dataset),
                args.export_visible,
                mapping=args.mapping,
                splits=splits,
                run_salt=args.run_salt,
            )
        if args.predictions is not None:
            result = run_sim_benchmark(
                str(args.dataset),
                splits=splits,
                predictions=str(args.predictions),
                mapping=str(args.mapping),
            )
            if exported is not None:
                result["visible_export"] = {
                    "path": str(args.export_visible),
                    "mapping": str(args.mapping),
                    "rows": exported,
                }
        elif exported is not None:
            result = {
                "visible_export": {
                    "path": str(args.export_visible),
                    "mapping": str(args.mapping),
                    "rows": exported,
                }
            }
        else:
            result = run_sim_benchmark(str(args.dataset), splits=splits)
    except (OSError, SimDatasetError, PredictionSchemaError, TypeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    # Escaping non-ASCII keeps the result valid when the Windows console is
    # configured for a legacy code page; JSON consumers recover the original
    # field names after parsing.
    print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
