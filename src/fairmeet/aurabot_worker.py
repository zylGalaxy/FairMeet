"""Private stdio bridge: no listening port, no independent QQ delivery path."""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

from .amap import AmapConfig, AmapPOI, AmapWeather
from .cache.l1_metro import MetroL1Cache
from .catalog import SEED_AREAS
from .coordinator import PlanningCoordinator
from .meal_preferences import MealPreferences
from .meal_session import MealSessionService
from .planner import MixedAreaAnchor
from .providers import GeoPoint, ProviderResponse


FRAME_BYTES = 256 * 1024


class LazyPOI:
    def search_around(self, *args, **kwargs):
        # Read the key only when authorization has succeeded. No startup ping.
        try:
            config = AmapConfig.from_env()
        except ValueError:
            return ProviderResponse("unavailable", None, "amap-poi", datetime.now().astimezone())
        return AmapPOI(config).search_around(*args, **kwargs)


def build_service(root: Path, data_dir: Path):
    cache = MetroL1Cache.from_file(root / "data/l1/metro/metro_snapshot.json")
    areas = []
    for profile in SEED_AREAS:
        try:
            station = cache.resolve_station(profile.nearest_station)
        except KeyError:
            continue
        areas.append(MixedAreaAnchor(profile, station.name, GeoPoint(station.lat, station.lon)))
    # L1-only session entry never calls the mixed router. Taxi remains explicit.
    coordinator = PlanningCoordinator(cache, None, LazyPOI(), areas, top_k=5)

    def weather(now):
        response = AmapWeather(AmapConfig.from_env()).outlook(GeoPoint(31.2304, 121.4737), now)
        return response.data if response.usable else None

    return MealSessionService(coordinator, weather_source=weather,
                              memory=MealPreferences(data_dir / "preferences.sqlite3"))


def _json_default(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError("unsupported JSON value")


def run(service, incoming, outgoing):
    """One bounded JSON object per line; every failure is sanitized."""
    while True:
        line = incoming.readline(FRAME_BYTES + 1)
        if not line:
            return
        if len(line.encode("utf-8")) > FRAME_BYTES or not line.endswith("\n"):
            return  # Oversize/framing failure: close rather than parse fragments.
        request_id = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            op = request["op"]
            if op not in {"prepare", "advance", "acknowledge"}:
                raise ValueError("unknown operation")
            result = getattr(service, op)(**request["args"])
            response = {"id": request_id, "ok": True, "result": result}
        except Exception as exc:
            code = {
                "unknown participant": "unknown_participant",
                "invalid message time": "invalid_message_time",
                "invalid normalized message": "invalid_message",
                "changed constraints require user evidence": "missing_change_evidence",
                "meal evidence is not visible": "invisible_evidence",
                "unsupported constraint field": "unsupported_constraint",
                "unsupported group constraint": "unsupported_constraint",
                "unsupported participant constraint": "unsupported_constraint",
                "meal turn expired": "turn_expired",
                "invalid meal decision": "invalid_action",
            }.get(str(exc), "request_rejected")
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            response = {"id": request_id, "ok": False, "error": "meal_request_failed", "code": code,
                        "site": f"{Path(frame.filename).name}:{frame.lineno}"}
        encoded = json.dumps(response, ensure_ascii=False, default=_json_default, separators=(",", ":"))
        if len(encoded.encode("utf-8")) + 1 > FRAME_BYTES:
            # Only fail this turn. Other groups and the last delivered ranking survive.
            encoded = json.dumps({"id": request_id, "ok": False, "code": "request_rejected"})
        outgoing.write(encoded + "\n")
        outgoing.flush()


def main():
    parser = argparse.ArgumentParser(description="FairMeet private Aurabot worker")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    # UTF-8 is explicit on Windows; worker errors never contain chat/provider data.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    run(build_service(args.root, args.data_dir), sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
