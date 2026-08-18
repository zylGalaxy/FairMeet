"""Run the checked-in offline example."""

from __future__ import annotations

import json
from pathlib import Path

from .io import parse_payload, result_to_dict
from .ranker import rank_areas


def main() -> int:
    example = Path(__file__).resolve().parents[2] / "examples" / "demo_request.json"
    payload = json.loads(example.read_text(encoding="utf-8"))
    request, candidates = parse_payload(payload)
    print(json.dumps(result_to_dict(rank_areas(candidates, request)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

