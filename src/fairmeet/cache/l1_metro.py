"""Read-only access to the locally refreshed L1 metro snapshot."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import Any


def _distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 6371.0088 * 2 * asin(sqrt(a))


@dataclass(frozen=True, slots=True)
class MetroStation:
    station_id: str
    name: str
    lon: float
    lat: float
    lines: tuple[str, ...]
    aliases: tuple[str, ...] = ()


class MetroL1Cache:
    """Load a snapshot once and expose station lookup and nearest-station queries."""

    def __init__(self, snapshot: dict[str, Any], *, path: Path | None = None) -> None:
        self.snapshot = snapshot
        self.path = path
        self.metadata = snapshot.get("metadata", {})
        self._stations = tuple(
            MetroStation(
                station_id=str(item["station_id"]),
                name=str(item["name"]),
                lon=float(item["lon"]),
                lat=float(item["lat"]),
                lines=tuple(str(line) for line in item.get("lines", ())),
                aliases=tuple(str(alias) for alias in item.get("aliases", ())),
            )
            for item in snapshot.get("stations", ())
        )
        self._by_id = {station.station_id: station for station in self._stations}
        self._by_name: dict[str, MetroStation] = {}
        for station in self._stations:
            for name in (station.name, *station.aliases):
                self._by_name[name.casefold()] = station

    @classmethod
    def from_file(cls, path: str | Path) -> "MetroL1Cache":
        file_path = Path(path)
        return cls(json.loads(file_path.read_text(encoding="utf-8")), path=file_path)

    @property
    def stations(self) -> tuple[MetroStation, ...]:
        return self._stations

    def resolve_station(self, name_or_id: str) -> MetroStation:
        station = self._by_id.get(name_or_id)
        if station is None:
            station = self._by_name.get(name_or_id.strip().casefold())
        if station is None:
            name = name_or_id.strip().casefold()
            # Exact names take precedence (including railway-station names).
            # Normalize only explicit station suffixes, never road/area text.
            for suffix in ("地铁站", "站"):
                if name.endswith(suffix):
                    base = name[:-len(suffix)].strip()
                    matches = {item.station_id: item for key in (base, base + "站")
                               if (item := self._by_name.get(key)) is not None}
                    if len(matches) == 1:
                        station = next(iter(matches.values()))
                    break
        if station is None:
            raise KeyError(f"unknown metro station: {name_or_id}")
        return station

    def nearest_station(self, *, lon: float, lat: float, max_distance_km: float | None = None) -> tuple[MetroStation, float]:
        if not self._stations:
            raise ValueError("metro snapshot has no stations")
        station, distance = min(
            ((item, _distance_km(lon, lat, item.lon, item.lat)) for item in self._stations),
            key=lambda pair: pair[1],
        )
        if max_distance_km is not None and distance > max_distance_km:
            raise LookupError(f"nearest station is {distance:.2f} km away")
        return station, distance

    def is_fresh(self, *, max_age_days: int = 45, now: datetime | None = None) -> bool:
        value = self.metadata.get("generated_at") or self.metadata.get("topology_retrieved_at")
        if not value:
            return False
        try:
            generated = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return False
        if generated.tzinfo is None:
            generated = generated.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        return current - generated <= timedelta(days=max_age_days)

    def edges(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.snapshot.get("edges", ()))
