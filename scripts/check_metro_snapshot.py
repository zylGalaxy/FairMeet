#!/usr/bin/env python3
"""Report whether a local L1 snapshot is fresh enough for coarse ranking."""

from __future__ import annotations

import argparse
from pathlib import Path

from fairmeet.cache.l1_metro import MetroL1Cache


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path, default=Path("data/l1/metro/metro_snapshot.json"))
    parser.add_argument("--max-age-days", type=int, default=45)
    args = parser.parse_args()
    cache = MetroL1Cache.from_file(args.snapshot)
    fresh = cache.is_fresh(max_age_days=args.max_age_days)
    print(f"{args.snapshot}: {'fresh' if fresh else 'stale or missing timestamp'}; stations={len(cache.stations)}")
    return 0 if fresh else 1


if __name__ == "__main__":
    raise SystemExit(main())
