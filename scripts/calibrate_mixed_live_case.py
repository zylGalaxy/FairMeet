#!/usr/bin/env python3
"""Run one opt-in sanitized mixed Metro/Taxi Amap calibration."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from fairmeet.amap import (
    AmapConfig,
    AmapDriving,
    AmapGeocoder,
    AmapPOI,
    AmapTransit,
    AmapUsageMeter,
)
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.evaluation.live_calibration import CALIBRATION_AREAS
from fairmeet.evaluation.mixed_live_case import run_mixed_live_case
from fairmeet.models import Weather
from fairmeet.planner import MixedAreaAnchor
from fairmeet.providers import GeoPoint
from fairmeet.qq import QQAdapter
from fairmeet.routing.mixed import MixedModeRouter


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one opt-in sanitized mixed Transit + Driving + POI calibration"
    )
    parser.add_argument(
        "--case",
        type=Path,
        default=Path("examples/mixed_mode_live_case.json"),
    )
    parser.add_argument(
        "--metro-snapshot",
        type=Path,
        default=Path("data/l1/metro/metro_snapshot.json"),
    )
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--restaurant-limit", type=int, default=3)
    parser.add_argument("--request-interval", type=float, default=0.4)
    parser.add_argument("--qps-retries", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.case.read_text(encoding="utf-8"))
    context = QQAdapter.from_payload(payload)
    weather = Weather(**payload["simulation_facts"]["weather"])
    threshold = int(payload.get("taxi_metro_access_threshold_meters", 1200))
    query = str(payload.get("restaurant_query", "餐厅"))
    output = args.output or Path("runs") / (
        "mixed-live-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ) / "report.json"

    config = AmapConfig.from_env(timeout_seconds=12)
    usage = AmapUsageMeter(
        min_interval_seconds=args.request_interval,
        max_qps_retries=args.qps_retries,
    )
    geocoder = AmapGeocoder(config, requester=usage)
    transit = AmapTransit(config, geocoder=geocoder, requester=usage)
    driving = AmapDriving(config, requester=usage)
    poi = AmapPOI(config, requester=usage)
    cache = MetroL1Cache.from_file(args.metro_snapshot)
    areas = tuple(
        MixedAreaAnchor(
            item.profile,
            item.station_name,
            GeoPoint(
                cache.resolve_station(item.station_name).lat,
                cache.resolve_station(item.station_name).lon,
            ),
        )
        for item in CALIBRATION_AREAS
    )

    try:
        report = run_mixed_live_case(
            context,
            cache=cache,
            geocoder=geocoder,
            router=MixedModeRouter(transit, driving),
            poi_provider=poi,
            usage=usage,
            areas=areas,
            weather=weather,
            top_k=args.top_k,
            restaurant_limit=args.restaurant_limit,
            restaurant_query=query,
            metro_access_threshold_meters=threshold,
        )
    except Exception as exc:
        report = {
            "case_id": context.group_id,
            "status": "failed",
            "error": str(exc),
            "automatic_qq_send": False,
            "amap_usage": usage.summary(),
        }

    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    usage_summary = report["amap_usage"]
    print(
        json.dumps(
            {
                "output": str(output),
                "status": report["status"],
                "accepted_area": (report.get("approval") or {}).get("area"),
                "amap_calls": usage_summary["total_calls"],
                "amap_success": usage_summary["successful_calls"],
                "amap_errors": usage_summary["provider_errors"] + usage_summary["exceptions"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
