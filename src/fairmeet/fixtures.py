"""Deterministic provider fixtures for tests and local demos.

Fixtures deliberately implement the public provider protocols. They model the
states an adapter must surface without making network calls in the ranker.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .models import RouteEstimate, Weather
from .providers import (
    GeoPoint,
    POI,
    ProviderResponse,
    ProviderStatus,
    TransitMatrix,
)

FIXTURE_TIME = datetime.fromisoformat("2026-08-22T10:00:00+08:00")


@dataclass(frozen=True, slots=True)
class FixtureGeocoder:
    records: dict[str, GeoPoint]
    response_status: ProviderStatus = "success"

    def geocode(self, address: str) -> ProviderResponse[GeoPoint]:
        point = self.records.get(address)
        status = self.response_status
        return ProviderResponse(status, point if status == "success" else None, "fixture-geocoder", FIXTURE_TIME)


@dataclass(frozen=True, slots=True)
class FixtureTransit:
    matrix: TransitMatrix
    response_status: ProviderStatus = "success"

    def route_matrix(
        self, origins: tuple[str, ...], destinations: tuple[str, ...]
    ) -> ProviderResponse[TransitMatrix]:
        del origins, destinations
        return ProviderResponse(
            self.response_status,
            self.matrix if self.response_status == "success" else None,
            "fixture-transit",
            FIXTURE_TIME,
        )


@dataclass(frozen=True, slots=True)
class FixtureWeather:
    weather: Weather
    response_status: ProviderStatus = "success"

    def forecast(self, location: GeoPoint, at: datetime) -> ProviderResponse[Weather]:
        del location, at
        return ProviderResponse(
            self.response_status,
            self.weather if self.response_status in {"success", "stale"} else None,
            "fixture-weather",
            FIXTURE_TIME,
            observed_at=FIXTURE_TIME,
        )


@dataclass(frozen=True, slots=True)
class FixturePOI:
    records: tuple[POI, ...]
    response_status: ProviderStatus = "success"

    def search(self, area: str, query: str = "restaurant") -> ProviderResponse[tuple[POI, ...]]:
        del query
        matches = tuple(item for item in self.records if item.area == area)
        return ProviderResponse(
            self.response_status,
            matches if self.response_status == "success" else None,
            "fixture-poi",
            FIXTURE_TIME,
        )

    def search_around(
        self,
        area: str,
        location: GeoPoint,
        query: str = "restaurant",
        *,
        radius_meters: int = 1500,
    ) -> ProviderResponse[tuple[POI, ...]]:
        del location, radius_meters
        return self.search(area, query)


def sample_providers() -> tuple[FixtureGeocoder, FixtureTransit, FixtureWeather, FixturePOI]:
    """Return a small all-success fixture bundle for deterministic examples."""
    origins = ("west", "east", "north")
    areas = ("People's Square", "中山公园")
    matrix: dict[tuple[str, str], RouteEstimate] = {}
    for origin in origins:
        for area in areas:
            minutes = {"west": 28, "east": 31, "north": 34}[origin]
            if area == "中山公园":
                minutes += {"west": -8, "east": 2, "north": 14}[origin]
            matrix[(origin, area)] = RouteEstimate(minutes, 1, 70, transit_modes=("metro",))
    pois = (
        POI("Fixture Hotpot", "People's Square", 31.231, 121.475, ("hotpot",), 90, True, 10),
        POI("Fixture Noodles", "中山公园", 31.219, 121.410, ("chinese",), 55, True, 8),
    )
    return (
        FixtureGeocoder({"west": GeoPoint(31.20, 121.40), "east": GeoPoint(31.23, 121.50)}),
        FixtureTransit(matrix),
        FixtureWeather(Weather("clear", 27, 0.1)),
        FixturePOI(pois),
    )
