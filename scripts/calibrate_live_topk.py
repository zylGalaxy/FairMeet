#!/usr/bin/env python3
"""Run a small, opt-in Sim-1K live route/POI calibration and save JSON."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from fairmeet.amap import AmapConfig, AmapGeocoder, AmapPOI, AmapTransit, AmapUsageMeter
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.evaluation.live_calibration import run_live_calibration, select_calibration_cases
from fairmeet.evaluation.sim_adapter import load_sim_split


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run opt-in live Amap Top-K route and restaurant calibration"
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("data/sim/fairmeet-sim-1k-v0"),
    )
    parser.add_argument("--split", default="test")
    parser.add_argument(
        "--metro-snapshot",
        type=Path,
        default=Path("data/l1/metro/metro_snapshot.json"),
    )
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--restaurant-limit", type=int, default=3)
    parser.add_argument(
        "--request-interval",
        type=float,
        default=0.4,
        help="minimum seconds between Amap calls (default: 0.4, about 2.5 QPS)",
    )
    parser.add_argument("--qps-retries", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20:
        parser.error("--samples must be between 1 and 20")
    if not 1 <= args.top_k <= 5:
        parser.error("--top-k must be between 1 and 5")

    output = args.output or Path("runs") / (
        "live-calibration-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ) / "report.json"
    config = AmapConfig.from_env(timeout_seconds=12)
    usage = AmapUsageMeter(
        min_interval_seconds=args.request_interval,
        max_qps_retries=args.qps_retries,
    )
    geocoder = AmapGeocoder(config, requester=usage)
    transit = AmapTransit(config, geocoder=geocoder, requester=usage)
    poi = AmapPOI(config, requester=usage)
    cases = select_calibration_cases(
        load_sim_split(args.dataset, args.split), count=args.samples
    )
    report = run_live_calibration(
        cases,
        cache=MetroL1Cache.from_file(args.metro_snapshot),
        transit=transit,
        poi_provider=poi,
        usage=usage,
        top_k=args.top_k,
        restaurant_limit=args.restaurant_limit,
    )
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    report["sample_ids"] = [case.sample_id for case in cases]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metrics = report["metrics"]
    amap = report["amap_usage"]
    print(
        json.dumps(
            {
                "output": str(output),
                "completed_samples": metrics["completed_samples"],
                "route_matrix_lookups": metrics["route_matrix_lookups"],
                "route_cache_hits": metrics["route_cache_hits"],
                "amap_calls": amap["total_calls"],
                "amap_success": amap["successful_calls"],
                "amap_errors": amap["provider_errors"] + amap["exceptions"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if metrics["completed_samples"] == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
