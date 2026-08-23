#!/usr/bin/env python3
"""Run a small live Amap smoke test and save normalized output as JSON."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from fairmeet.amap import AmapConfig, AmapGeocoder, AmapPOI, AmapTransit, AmapWeather


def _response(result: object, elapsed: float) -> dict:
    return {
        "status": result.status,
        "source": result.source,
        "fetched_at": result.fetched_at.isoformat(),
        "elapsed_seconds": round(elapsed, 3),
        "error": result.error,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Save normalized live Amap smoke-test output")
    parser.add_argument("--output", type=Path, default=Path("tmp/amap_smoke.json"))
    parser.add_argument("--origin", default="上海市人民广场")
    parser.add_argument("--destination", default="徐家汇")
    parser.add_argument("--poi-query", default="火锅")
    args = parser.parse_args()

    config = AmapConfig.from_env(timeout_seconds=12)
    geocoder = AmapGeocoder(config)
    output: dict[str, object] = {"generated_at": datetime.now(timezone.utc).isoformat(), "requests": {}}

    started = time.perf_counter()
    origin = geocoder.geocode(args.origin)
    item = _response(origin, time.perf_counter() - started)
    if origin.usable:
        item["data"] = {"latitude": origin.data.latitude, "longitude": origin.data.longitude}
    output["requests"]["geocode"] = item

    started = time.perf_counter()
    weather = AmapWeather(config).forecast(origin.data, datetime.now(timezone.utc)) if origin.usable else None
    if weather is not None:
        item = _response(weather, time.perf_counter() - started)
        if weather.usable:
            item["data"] = {"condition": weather.data.condition, "temperature_c": weather.data.temperature_c}
        output["requests"]["weather"] = item
    else:
        output["requests"]["weather"] = {"status": "skipped", "reason": "geocode unavailable"}

    started = time.perf_counter()
    poi = AmapPOI(config).search(args.origin, args.poi_query)
    item = _response(poi, time.perf_counter() - started)
    if poi.usable:
        item["data"] = {"count": len(poi.data), "names": [record.name for record in poi.data[:5]]}
    output["requests"]["poi"] = item

    started = time.perf_counter()
    transit = AmapTransit(config, geocoder=geocoder).route_matrix((args.origin,), (args.destination,))
    item = _response(transit, time.perf_counter() - started)
    route = transit.data.get((args.origin, args.destination)) if transit.usable else None
    if route is not None:
        item["data"] = {
            "origin": args.origin,
            "destination": args.destination,
            "available": route.available,
            "travel_minutes": route.travel_minutes,
            "transfers": route.transfers,
            "outdoor_walk_meters": route.outdoor_walk_meters,
            "transit_modes": list(route.transit_modes),
        }
    output["requests"]["transit"] = item

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0 if all(item.get("status") in {"success", "skipped"} for item in output["requests"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
