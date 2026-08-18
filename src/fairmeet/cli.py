"""Command-line entry point for JSON ranking requests."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TextIO

from .io import parse_payload, result_to_dict
from .ranker import rank_areas


def _open_input(path: str) -> TextIO:
    if path == "-":
        return sys.stdin
    return Path(path).open("r", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Rank FairMeet commercial-area candidates")
    parser.add_argument("input", help="JSON request path, or - for stdin")
    args = parser.parse_args()

    try:
        stream = _open_input(args.input)
        try:
            payload = json.load(stream)
        finally:
            if stream is not sys.stdin:
                stream.close()
        request, candidates = parse_payload(payload)
        result = rank_areas(candidates, request)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    print(json.dumps(result_to_dict(result), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

