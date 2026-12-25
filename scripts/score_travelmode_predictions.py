"""Score strict Luna/LLM predictions against TravelMode-50 labels."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from fairmeet.evaluation.travelmode_benchmark import score_travelmode_predictions


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("data/sim/fairmeet-travelmode-50-v0"))
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--split", action="append", choices=("dev", "validation", "test"), default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = score_travelmode_predictions(
        args.dataset,
        args.predictions,
        args.mapping,
        splits=tuple(args.split or ("dev", "validation", "test")),
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")


if __name__ == "__main__":
    main()
