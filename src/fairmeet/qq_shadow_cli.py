"""Run the QQ shadow workflow against a manually authored JSON context."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .cache.l1_metro import MetroL1Cache
from .catalog import SEED_AREAS
from .extraction import FixtureChatExtractor
from .models import Weather
from .qq import QQAdapter
from .shadow import QQShadowRuntime, write_run_record


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate an unsent FairMeet draft from simulated QQ messages")
    parser.add_argument("input", type=Path, help="QQ simulation JSON file")
    parser.add_argument("--snapshot", type=Path, default=Path("examples/qq_demo_metro.json"))
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    record_group = parser.add_mutually_exclusive_group()
    record_group.add_argument(
        "--no-record",
        action="store_const",
        const="none",
        dest="record_mode",
        help="Do not write any run record",
    )
    record_group.add_argument(
        "--replayable-record",
        action="store_const",
        const="replayable",
        dest="record_mode",
        help="Explicitly retain messages and outputs; use only with approved synthetic data",
    )
    parser.set_defaults(record_mode="audit")
    args = parser.parse_args()

    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        context = QQAdapter.from_payload(payload)
        weather = Weather(**payload["simulation_facts"]["weather"])
        runtime = QQShadowRuntime(MetroL1Cache.from_file(args.snapshot), FixtureChatExtractor(), SEED_AREAS)
        result, constraints = runtime.process(context, weather)
        run_dir = (
            None
            if args.record_mode == "none"
            else write_run_record(
                args.runs_dir,
                context,
                constraints,
                result,
                retention=args.record_mode,
            )
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    output = asdict(result)
    output["run_dir"] = str(run_dir) if run_dir else None
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
