"""Provider-independent contracts for dynamic planning facts.

The deterministic ranker consumes normalized domain objects. Provider adapters
may fetch those objects from Amap or another service, but they must expose
timestamps and failure states through :class:`ProviderResponse` first.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Generic, Literal, Mapping, Protocol, TypeVar

from .models import RouteEstimate, Weather


ProviderStatus = Literal["success", "timeout", "unavailable", "stale"]
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class ProviderResponse(Generic[T]):
    """A normalized provider result with explicit freshness and failure state."""

    status: ProviderStatus
    data: T | None
    source: str
    fetched_at: datetime
    observed_at: datetime | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"success", "timeout", "unavailable", "stale"}:
            raise ValueError(f"unknown provider status: {self.status}")
        if not self.source.strip():
            raise ValueError("provider source is required")
        if self.fetched_at.tzinfo is None:
            raise ValueError("fetched_at must be timezone-aware")
        if self.observed_at is not None and self.observed_at.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")
        if self.status == "success" and self.data is None:
            raise ValueError("successful provider response requires data")

    @property
    def usable(self) -> bool:
        """Whether the planner may use this response as current fact data."""
        return self.status == "success" and self.data is not None


@dataclass(frozen=True, slots=True)
class GeoPoint:
    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not -90 <= self.latitude <= 90 or not -180 <= self.longitude <= 180:
            raise ValueError("invalid geographic coordinate")


@dataclass(frozen=True, slots=True)
class POI:
    """Normalized restaurant/venue record used by the later restaurant stage."""

    name: str
    area: str
    latitude: float
    longitude: float
    cuisines: tuple[str, ...] = ()
    price_per_person: int | None = None
    indoor: bool | None = None
    capacity: int | None = None
    provider_id: str | None = None
    address: str | None = None
    type_name: str | None = None
    typecode: str | None = None
    phone: str | None = None
    opening_hours: str | None = None
    rating: float | None = None
    distance_meters: int | None = None


# Keyed by the participant origin and normalized area name.
TransitMatrix = Mapping[tuple[str, str], RouteEstimate]


class GeocodingProvider(Protocol):
    def geocode(self, address: str) -> ProviderResponse[GeoPoint]: ...


class TransitMatrixProvider(Protocol):
    def route_matrix(
        self, origins: tuple[str, ...], destinations: tuple[str, ...]
    ) -> ProviderResponse[TransitMatrix]: ...


class PointDrivingProvider(Protocol):
    def route_matrix_points(
        self,
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
        *,
        departure_at: datetime,
    ) -> ProviderResponse[TransitMatrix]: ...


class WeatherProvider(Protocol):
    def forecast(self, location: GeoPoint, at: datetime) -> ProviderResponse[Weather]: ...


class POIProvider(Protocol):
    def search(self, area: str, query: str = "restaurant") -> ProviderResponse[tuple[POI, ...]]: ...


class AreaPOIProvider(Protocol):
    """POI provider capable of a radius-bounded search around an area anchor."""

    def search_around(
        self,
        area: str,
        location: GeoPoint,
        query: str = "restaurant",
        *,
        radius_meters: int = 1500,
    ) -> ProviderResponse[tuple[POI, ...]]: ...
