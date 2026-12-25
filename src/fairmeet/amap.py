"""Opt-in Amap Web Service adapters.

The adapters use only the standard library and read ``AMAP_WEB_KEY`` from the
process environment. ``AMAP_API_KEY`` remains a compatibility fallback. Nothing in this module performs a request at import time;
construct an adapter and call it explicitly to opt in to live traffic.
"""

from __future__ import annotations

import json
import math
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from .models import RouteEstimate, Weather
from .providers import GeoPoint, POI, ProviderResponse, TransitMatrix
from .weather import DailyForecast, SHANGHAI_TIMEZONE, WeatherOutlook


AMAP_SOURCE = "amap-web-service"
AMAP_BASE_URL = "https://restapi.amap.com"
SHANGHAI_TAXI_FARE_SOURCE = "https://jtw.sh.gov.cn/czqcyj/index.html"


class AmapConfigurationError(ValueError):
    """Raised when the adapter cannot be configured safely."""


class JsonRequester(Protocol):
    def __call__(self, url: str, timeout: float) -> dict[str, Any]: ...


def _request_json(url: str, timeout: float) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "fairmeet/0.1"})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed HTTPS base URL
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Amap response must be a JSON object")
    return payload


@dataclass(frozen=True, slots=True)
class AmapCall:
    """One secret-free HTTP call observation."""

    endpoint: str
    status: str
    elapsed_seconds: float
    info: str | None = None


@dataclass(slots=True)
class AmapUsageMeter:
    """Requester wrapper that counts live Amap calls without retaining URLs/keys."""

    requester: JsonRequester = _request_json
    min_interval_seconds: float = 0.0
    max_qps_retries: int = 0
    retry_backoff_seconds: float = 0.75
    calls: list[AmapCall] = field(default_factory=list)
    _last_started: float | None = field(default=None, init=False, repr=False)

    def __call__(self, url: str, timeout: float) -> dict[str, Any]:
        endpoint = urlparse(url).path
        attempt = 0
        while True:
            if self._last_started is not None and self.min_interval_seconds > 0:
                remaining = self.min_interval_seconds - (time.perf_counter() - self._last_started)
                if remaining > 0:
                    time.sleep(remaining)
            started = time.perf_counter()
            self._last_started = started
            try:
                payload = self.requester(url, timeout)
            except Exception:
                self.calls.append(
                    AmapCall(endpoint, "exception", round(time.perf_counter() - started, 4))
                )
                raise
            status = "success" if payload.get("status") == "1" else "provider_error"
            info = None if status == "success" else str(payload.get("info", "provider error"))[:160]
            self.calls.append(
                AmapCall(endpoint, status, round(time.perf_counter() - started, 4), info)
            )
            if (
                status == "provider_error"
                and info == "CUQPS_HAS_EXCEEDED_THE_LIMIT"
                and attempt < self.max_qps_retries
            ):
                attempt += 1
                time.sleep(self.retry_backoff_seconds * attempt)
                continue
            return payload

    def summary(self) -> dict[str, Any]:
        by_endpoint: dict[str, dict[str, Any]] = {}
        for call in self.calls:
            item = by_endpoint.setdefault(
                call.endpoint,
                {"calls": 0, "success": 0, "provider_error": 0, "exception": 0, "elapsed_seconds": 0.0},
            )
            item["calls"] += 1
            item[call.status] += 1
            item["elapsed_seconds"] += call.elapsed_seconds
        for item in by_endpoint.values():
            item["elapsed_seconds"] = round(item["elapsed_seconds"], 3)
        provider_error_info: dict[str, int] = {}
        for call in self.calls:
            if call.status == "provider_error" and call.info:
                provider_error_info[call.info] = provider_error_info.get(call.info, 0) + 1
        elapsed = sorted(call.elapsed_seconds for call in self.calls)
        return {
            "total_calls": len(self.calls),
            "successful_calls": sum(call.status == "success" for call in self.calls),
            "provider_errors": sum(call.status == "provider_error" for call in self.calls),
            "exceptions": sum(call.status == "exception" for call in self.calls),
            "elapsed_seconds": round(sum(elapsed), 3),
            "p50_seconds": _percentile(elapsed, 0.50),
            "p95_seconds": _percentile(elapsed, 0.95),
            "by_endpoint": by_endpoint,
            "provider_error_info": provider_error_info,
        }


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    index = max(0, min(len(values) - 1, round((len(values) - 1) * fraction)))
    return round(values[index], 3)


@dataclass(frozen=True, slots=True)
class AmapConfig:
    api_key: str
    city: str = "上海"
    timeout_seconds: float = 8.0

    def __post_init__(self) -> None:
        if not self.api_key.strip():
            raise AmapConfigurationError("AMAP_API_KEY is empty")
        if not self.city.strip():
            raise AmapConfigurationError("Amap city is required")
        if self.timeout_seconds <= 0:
            raise AmapConfigurationError("timeout_seconds must be positive")

    @classmethod
    def from_env(cls, *, city: str = "上海", timeout_seconds: float = 8.0) -> "AmapConfig":
        api_key = os.environ.get("AMAP_WEB_KEY", "").strip() or os.environ.get("AMAP_API_KEY", "").strip()
        if not api_key:
            raise AmapConfigurationError("AMAP_WEB_KEY is not configured")
        return cls(api_key=api_key, city=city, timeout_seconds=timeout_seconds)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _AmapAdapter:
    def __init__(self, config: AmapConfig, *, requester: JsonRequester = _request_json) -> None:
        self.config = config
        self._requester = requester

    def _get(self, path: str, **params: str | int) -> ProviderResponse[dict[str, Any]]:
        fetched_at = _now()
        query = {key: str(value) for key, value in params.items()}
        query["key"] = self.config.api_key
        url = f"{AMAP_BASE_URL}{path}?{urlencode(query)}"
        try:
            payload = self._requester(url, self.config.timeout_seconds)
        except (TimeoutError, socket.timeout):
            return ProviderResponse("timeout", None, AMAP_SOURCE, fetched_at, error="request timed out")
        except HTTPError as exc:
            return ProviderResponse("unavailable", None, AMAP_SOURCE, fetched_at, error=f"HTTP {exc.code}")
        except (URLError, OSError, ValueError, json.JSONDecodeError):
            return ProviderResponse("unavailable", None, AMAP_SOURCE, fetched_at, error="provider request failed")

        if payload.get("status") != "1":
            info = str(payload.get("info", "provider returned an error"))
            return ProviderResponse("unavailable", None, AMAP_SOURCE, fetched_at, error=info[:160])
        return ProviderResponse("success", payload, AMAP_SOURCE, fetched_at)


class AmapGeocoder(_AmapAdapter):
    def geocode(self, address: str) -> ProviderResponse[GeoPoint]:
        if not address.strip():
            return ProviderResponse("unavailable", None, AMAP_SOURCE, _now(), error="address is empty")
        response = self._get("/v3/geocode/geo", address=address, city=self.config.city)
        if not response.usable:
            return ProviderResponse(response.status, None, response.source, response.fetched_at, error=response.error)
        try:
            location = response.data["geocodes"][0]["location"]
            longitude, latitude = (float(value) for value in location.split(",", 1))
            point = GeoPoint(latitude=latitude, longitude=longitude)
        except (KeyError, IndexError, TypeError, ValueError):
            return ProviderResponse("unavailable", None, AMAP_SOURCE, response.fetched_at, error="invalid geocode payload")
        return ProviderResponse("success", point, AMAP_SOURCE, response.fetched_at)


class AmapWeather(_AmapAdapter):
    def forecast(self, location: GeoPoint, at: datetime) -> ProviderResponse[Weather]:
        reference = at or _now()
        if reference.tzinfo is None:
            raise ValueError("weather target time must be timezone-aware")
        response = self.outlook(location, _now())
        if not response.usable:
            return ProviderResponse(response.status, None, response.source, response.fetched_at, error=response.error)
        weather = response.data.for_date(reference.astimezone(SHANGHAI_TIMEZONE).date(), reference)
        if weather is None:
            return ProviderResponse("unavailable", None, response.source, response.fetched_at, error="target date is outside forecast coverage")
        return ProviderResponse("success", weather, response.source, response.fetched_at, observed_at=response.observed_at)

    def outlook(self, location: GeoPoint, reference_at: datetime) -> ProviderResponse[WeatherOutlook]:
        # Forecasts describe the configured pilot city, not an exact point.
        del location
        if reference_at.tzinfo is None:
            raise ValueError("weather reference time must be timezone-aware")
        city = "310000" if self.config.city in {"上海", "上海市"} else self.config.city
        response = self._get("/v3/weather/weatherInfo", city=city, extensions="all")
        if not response.usable:
            return ProviderResponse(response.status, None, response.source, response.fetched_at, error=response.error)
        try:
            forecast = response.data["forecasts"][0]
            published = datetime.fromisoformat(forecast["reporttime"])
            if published.tzinfo is None:
                published = published.replace(tzinfo=SHANGHAI_TIMEZONE)
            age = reference_at - published
            if age > timedelta(hours=36) or age < -timedelta(minutes=5):
                return ProviderResponse("stale", None, response.source, response.fetched_at, observed_at=published, error="forecast publication is not current")
            today = reference_at.astimezone(SHANGHAI_TIMEZONE).date()
            days: dict[date, DailyForecast] = {}
            for raw in forecast["casts"]:
                try:
                    day = date.fromisoformat(raw["date"])
                    if not today <= day <= today + timedelta(days=3):
                        continue
                    days[day] = DailyForecast(
                        day, raw["dayweather"], raw["nightweather"],
                        float(raw["daytemp"]), float(raw["nighttemp"]),
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
            outlook = WeatherOutlook(
                tuple(days[key] for key in sorted(days)), response.source, published, response.fetched_at
            )
        except (KeyError, IndexError, TypeError, ValueError):
            return ProviderResponse("unavailable", None, response.source, response.fetched_at, error="invalid forecast payload")
        return ProviderResponse("success", outlook, response.source, response.fetched_at, observed_at=published)


class AmapPOI(_AmapAdapter):
    def search(self, area: str, query: str = "餐厅") -> ProviderResponse[tuple[POI, ...]]:
        if not area.strip() or not query.strip():
            return ProviderResponse("unavailable", None, AMAP_SOURCE, _now(), error="area and query are required")
        response = self._get(
            "/v3/place/text",
            keywords=f"{area} {query}",
            city=self.config.city,
            citylimit="true",
            types="050000",
            offset=25,
            page=1,
            extensions="all",
        )
        return self._normalize(response, area)

    def search_around(
        self,
        area: str,
        location: GeoPoint,
        query: str = "餐厅",
        *,
        radius_meters: int = 1500,
    ) -> ProviderResponse[tuple[POI, ...]]:
        """Search a geofenced accepted area rather than the whole city."""

        if not area.strip() or not query.strip():
            return ProviderResponse("unavailable", None, AMAP_SOURCE, _now(), error="area and query are required")
        if not 1 <= radius_meters <= 50_000:
            return ProviderResponse("unavailable", None, AMAP_SOURCE, _now(), error="invalid POI radius")
        response = self._get(
            "/v3/place/around",
            location=f"{location.longitude},{location.latitude}",
            keywords=query,
            types="050000",
            radius=radius_meters,
            sortrule="distance",
            offset=25,
            page=1,
            extensions="all",
        )
        return self._normalize(response, area)

    @staticmethod
    def _normalize(
        response: ProviderResponse[dict[str, Any]], area: str
    ) -> ProviderResponse[tuple[POI, ...]]:
        if not response.usable:
            return ProviderResponse(response.status, None, response.source, response.fetched_at, error=response.error)
        records: list[POI] = []
        rows = response.data.get("pois") if isinstance(response.data, dict) else None
        if not isinstance(rows, list):
            return ProviderResponse("unavailable", None, AMAP_SOURCE, response.fetched_at, error="invalid POI payload")
        partial = False
        for item in rows:
            try:
                if not isinstance(item, dict):
                    raise ValueError("invalid row")
                type_name = str(item.get("type", ""))
                typecode = str(item.get("typecode", ""))
                if typecode and not typecode.startswith("05"):
                    continue
                if not isinstance(item.get("name"), str) or not item["name"].strip() or not isinstance(item.get("location"), str):
                    raise ValueError("missing name or coordinates")
                longitude, latitude = (float(value) for value in item["location"].split(",", 1))
                GeoPoint(latitude, longitude)
                biz_ext = item.get("biz_ext") if isinstance(item.get("biz_ext"), dict) else {}
                cost = _optional_float(biz_ext.get("cost"))
                rating = _optional_float(biz_ext.get("rating"))
                distance = _optional_float(item.get("distance"))
                if any(v is not None and (not math.isfinite(v) or v < 0) for v in (cost, rating, distance)):
                    raise ValueError("invalid POI metric")
                open_time = biz_ext.get("open_time") or biz_ext.get("opentime2")
                records.append(
                    POI(
                        name=str(item["name"]),
                        area=area,
                        latitude=latitude,
                        longitude=longitude,
                        cuisines=(type_name or "餐饮服务",),
                        price_per_person=round(cost) if cost is not None else None,
                        indoor=None,
                        provider_id=str(item.get("id")) if item.get("id") else None,
                        address=_optional_text(item.get("address")),
                        type_name=type_name or None,
                        typecode=typecode or None,
                        phone=_optional_text(item.get("tel")),
                        opening_hours=_optional_text(open_time),
                        rating=rating,
                        distance_meters=round(distance) if distance is not None else None,
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                partial = True
        if partial and not records:
            return ProviderResponse("unavailable", None, AMAP_SOURCE, response.fetched_at, error="invalid POI payload")
        return ProviderResponse("success", tuple(records), AMAP_SOURCE, response.fetched_at,
                                error="partial_poi" if partial else None)


@dataclass(frozen=True, slots=True)
class ShanghaiTaxiFarePolicy:
    """Distance-only upper-bound estimate for Shanghai city cruising taxis.

    It deliberately excludes low-speed waiting and holiday surcharges. The
    estimate is not a quote for ride-hailing platforms.
    """

    base_fare_yuan: float = 16.0
    included_distance_meters: int = 3_000
    per_km_yuan: float = 2.7
    long_distance_start_meters: int = 15_000
    long_distance_multiplier: float = 1.5
    night_multiplier: float = 1.3
    peak_upper_multiplier: float = 1.05
    source: str = SHANGHAI_TAXI_FARE_SOURCE
    as_of: str = "2026-01-12"

    def estimate(self, distance_meters: int, departure_at: datetime) -> float:
        if distance_meters < 0:
            raise ValueError("taxi distance cannot be negative")
        if departure_at.tzinfo is None:
            raise ValueError("taxi departure time must be timezone-aware")
        if distance_meters <= self.included_distance_meters:
            fare = self.base_fare_yuan
        else:
            standard_end = min(distance_meters, self.long_distance_start_meters)
            standard_km = (standard_end - self.included_distance_meters) / 1000
            long_km = max(0, distance_meters - self.long_distance_start_meters) / 1000
            fare = (
                self.base_fare_yuan
                + standard_km * self.per_km_yuan
                + long_km * self.per_km_yuan * self.long_distance_multiplier
            )
        hour = departure_at.hour
        if hour >= 23 or hour < 5:
            fare *= self.night_multiplier
        elif departure_at.weekday() < 5 and (7 <= hour < 10 or 16 <= hour < 19):
            # Operators may choose 0% or +5%; use the upper bound for planning.
            fare *= self.peak_upper_multiplier
        return round(fare, 2)


class AmapDriving(_AmapAdapter):
    """Normalize Amap driving routes for explicitly opted-in taxi riders."""

    def __init__(
        self,
        config: AmapConfig,
        *,
        requester: JsonRequester = _request_json,
        fare_policy: ShanghaiTaxiFarePolicy | None = None,
    ) -> None:
        super().__init__(config, requester=requester)
        self.fare_policy = fare_policy or ShanghaiTaxiFarePolicy()
        self._route_cache: dict[tuple[float, float, float, float, str], RouteEstimate | None] = {}
        self.route_cache_hits = 0

    def route_matrix_points(
        self,
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
        *,
        departure_at: datetime,
    ) -> ProviderResponse[TransitMatrix]:
        matrix: dict[tuple[str, str], RouteEstimate] = {}
        fare_band = _taxi_fare_band(departure_at)
        for origin_name, origin in origins.items():
            for destination_name, destination in destinations.items():
                key = (
                    round(origin.longitude, 6),
                    round(origin.latitude, 6),
                    round(destination.longitude, 6),
                    round(destination.latitude, 6),
                    fare_band,
                )
                if key in self._route_cache:
                    self.route_cache_hits += 1
                    route = self._route_cache[key]
                else:
                    route = self._route(origin, destination, departure_at)
                    self._route_cache[key] = route
                matrix[(origin_name, destination_name)] = route or RouteEstimate(
                    0,
                    0,
                    None,
                    available=False,
                    source=AMAP_SOURCE,
                    transit_modes=("taxi",),
                    mode="taxi",
                )
        return ProviderResponse("success", matrix, AMAP_SOURCE, _now())

    def _route(
        self, origin: GeoPoint, destination: GeoPoint, departure_at: datetime
    ) -> RouteEstimate | None:
        response = self._get(
            "/v3/direction/driving",
            origin=f"{origin.longitude},{origin.latitude}",
            destination=f"{destination.longitude},{destination.latitude}",
            strategy=0,
            extensions="base",
        )
        if not response.usable:
            return None
        try:
            paths = response.data["route"]["paths"]
            path = min(paths, key=lambda item: float(item["duration"]))
            minutes = round(float(path["duration"]) / 60)
            distance = round(float(path["distance"]))
            return RouteEstimate(
                travel_minutes=minutes,
                transfers=0,
                outdoor_walk_meters=0,
                source=AMAP_SOURCE,
                transit_modes=("taxi",),
                mode="taxi",
                distance_meters=distance,
                walking_distance_meters=0,
                estimated_cost_yuan=self.fare_policy.estimate(distance, departure_at),
                cost_source=f"{self.fare_policy.source} (distance-only upper-bound estimate)",
            )
        except (KeyError, IndexError, TypeError, ValueError):
            return None


class AmapTransit(_AmapAdapter):
    def __init__(
        self,
        config: AmapConfig,
        *,
        geocoder: AmapGeocoder,
        requester: JsonRequester = _request_json,
    ) -> None:
        super().__init__(config, requester=requester)
        self._geocoder = geocoder
        self._route_cache: dict[tuple[float, float, float, float], RouteEstimate | None] = {}
        self.route_cache_hits = 0
        self.local_proximity_routes = 0

    def route_matrix(
        self, origins: tuple[str, ...], destinations: tuple[str, ...]
    ) -> ProviderResponse[TransitMatrix]:
        matrix: dict[tuple[str, str], RouteEstimate] = {}
        for origin in dict.fromkeys(origins):
            origin_point = self._geocoder.geocode(origin)
            if not origin_point.usable:
                return ProviderResponse(origin_point.status, None, AMAP_SOURCE, origin_point.fetched_at, error=origin_point.error)
            for destination in dict.fromkeys(destinations):
                destination_point = self._geocoder.geocode(destination)
                if not destination_point.usable:
                    return ProviderResponse(destination_point.status, None, AMAP_SOURCE, destination_point.fetched_at, error=destination_point.error)
                route = self._route(origin_point.data, destination_point.data)
                if route is None:
                    matrix[(origin, destination)] = RouteEstimate(0, 0, 0, available=False, source=AMAP_SOURCE)
                else:
                    matrix[(origin, destination)] = route
        return ProviderResponse("success", matrix, AMAP_SOURCE, _now())

    def route_matrix_points(
        self,
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
    ) -> ProviderResponse[TransitMatrix]:
        """Route already-resolved points, avoiding redundant geocoding calls."""

        matrix: dict[tuple[str, str], RouteEstimate] = {}
        for origin_name, origin in origins.items():
            for destination_name, destination in destinations.items():
                key = (
                    round(origin.longitude, 6),
                    round(origin.latitude, 6),
                    round(destination.longitude, 6),
                    round(destination.latitude, 6),
                )
                if key in self._route_cache:
                    self.route_cache_hits += 1
                    route = self._route_cache[key]
                elif _point_distance_meters(origin, destination) <= 300:
                    self.local_proximity_routes += 1
                    route = RouteEstimate(
                        0, 0, round(_point_distance_meters(origin, destination)),
                        source="local-proximity", transit_modes=("walk",),
                    )
                    self._route_cache[key] = route
                else:
                    route = self._route(origin, destination)
                    self._route_cache[key] = route
                matrix[(origin_name, destination_name)] = route or RouteEstimate(
                    0, 0, 0, available=False, source=AMAP_SOURCE
                )
        return ProviderResponse("success", matrix, AMAP_SOURCE, _now())

    def _route(self, origin: GeoPoint, destination: GeoPoint) -> RouteEstimate | None:
        response = self._get(
            "/v3/direction/transit/integrated",
            origin=f"{origin.longitude},{origin.latitude}",
            destination=f"{destination.longitude},{destination.latitude}",
            city=self.config.city,
            strategy=0,
        )
        if not response.usable:
            return None
        try:
            transits = response.data["route"]["transits"]
            candidates = [
                (transit, self._transit_modes(transit))
                for transit in transits
                if "bus" not in self._transit_modes(transit)
            ]
            if not candidates:
                return None
            transit, modes = min(
                candidates,
                key=lambda item: (
                    0 if "metro" in item[1] else 1,
                    float(item[0].get("duration", float("inf"))),
                ),
            )
            minutes = round(float(transit["duration"]) / 60)
            walking = int(float(transit.get("walking_distance", 0)))
            distance = _optional_float(transit.get("distance"))
            transfers = max(0, len(transit.get("segments", [])) - 1)
            return RouteEstimate(
                minutes,
                transfers,
                None,
                source=AMAP_SOURCE,
                transit_modes=modes,
                mode="metro",
                distance_meters=round(distance) if distance is not None else None,
                walking_distance_meters=walking,
            )
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    @staticmethod
    def _transit_modes(transit: dict[str, Any]) -> tuple[str, ...]:
        """Classify Amap integrated-transit segments for metro-first routing."""
        modes: list[str] = []
        for segment in transit.get("segments", ()):
            if not isinstance(segment, dict):
                continue
            bus = segment.get("bus")
            if bus is not None:
                buslines = bus.get("buslines", ()) if isinstance(bus, dict) else ()
                for line in buslines:
                    if not isinstance(line, dict):
                        continue
                    labels = f"{line.get('type', '')} {line.get('name', '')}".lower()
                    mode = "metro" if any(token in labels for token in ("地铁", "metro", "subway")) else "bus"
                    if mode not in modes:
                        modes.append(mode)
            if segment.get("railway") is not None and "railway" not in modes:
                modes.append("railway")
        return tuple(modes)


def _optional_text(value: Any) -> str | None:
    if isinstance(value, list):
        value = ";".join(str(item) for item in value if str(item).strip())
    text = str(value).strip() if value is not None else ""
    return text or None


def _optional_float(value: Any) -> float | None:
    try:
        text = str(value).strip()
        return float(text) if text else None
    except (TypeError, ValueError):
        return None


def _point_distance_meters(a: GeoPoint, b: GeoPoint) -> float:
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(b.longitude - a.longitude)
    value = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6_371_008.8 * 2 * math.asin(math.sqrt(value))


def _taxi_fare_band(value: datetime) -> str:
    hour = value.hour
    if hour >= 23 or hour < 5:
        return "night"
    if value.weekday() < 5 and (7 <= hour < 10 or 16 <= hour < 19):
        return "weekday_peak"
    return "normal"
