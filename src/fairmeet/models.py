"""Core immutable domain models for area selection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType
from typing import Literal, Mapping


TravelMode = Literal["metro", "taxi"]
ModePolicy = Literal["default", "fixed", "conditional", "last_resort"]


def _normalized(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip().lower() for value in values if value.strip()))


@dataclass(frozen=True, slots=True)
class MetroAccess:
    nearest_station: str | None = None
    station_status: str = "unknown"
    walking_distance_meters: int | None = None
    usable: bool = False

    def __post_init__(self) -> None:
        if self.walking_distance_meters is not None and self.walking_distance_meters < 0:
            raise ValueError("metro walking distance cannot be negative")
        if self.usable and not self.nearest_station:
            raise ValueError("usable metro access requires a nearest station")


@dataclass(frozen=True, slots=True)
class ResolvedOrigin:
    """Compatibility-first canonical origin representation.

    ``Participant.origin`` remains the raw text boundary for existing callers;
    this value carries coordinates and metro access once resolution has run.
    """

    raw_location: str
    latitude: float | None = None
    longitude: float | None = None
    metro_access: MetroAccess | None = None

    def __post_init__(self) -> None:
        if not self.raw_location.strip():
            raise ValueError("raw_location is required")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("origin latitude and longitude must be supplied together")
        if self.latitude is not None and not (-90 <= self.latitude <= 90 and -180 <= self.longitude <= 180):
            raise ValueError("invalid origin coordinates")

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None


@dataclass(frozen=True, slots=True)
class TravelPreference:
    primary_mode: TravelMode = "metro"
    fallback_mode: TravelMode | None = None
    mode_policy: ModePolicy = "default"
    max_taxi_cost_yuan: float | None = None
    max_taxi_distance_km: float | None = None

    def __post_init__(self) -> None:
        if self.primary_mode not in {"metro", "taxi"}:
            raise ValueError("primary_mode must be metro or taxi")
        if self.fallback_mode not in {None, "metro", "taxi"}:
            raise ValueError("fallback_mode must be metro, taxi, or null")
        if self.fallback_mode == self.primary_mode:
            raise ValueError("fallback_mode must differ from primary_mode")
        if self.mode_policy not in {"default", "fixed", "conditional", "last_resort"}:
            raise ValueError("invalid mode_policy")
        if self.mode_policy == "fixed" and self.fallback_mode is not None:
            raise ValueError("fixed travel mode cannot define a fallback")
        if self.max_taxi_cost_yuan is not None and self.max_taxi_cost_yuan <= 0:
            raise ValueError("max_taxi_cost_yuan must be positive")
        if self.max_taxi_distance_km is not None and self.max_taxi_distance_km <= 0:
            raise ValueError("max_taxi_distance_km must be positive")


@dataclass(frozen=True, slots=True)
class Participant:
    name: str
    origin: str
    max_travel_minutes: int | None = None
    resolved_origin: ResolvedOrigin | None = None
    travel: TravelPreference = field(default_factory=TravelPreference)

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.origin.strip():
            raise ValueError("participant name and origin are required")
        if self.max_travel_minutes is not None and self.max_travel_minutes <= 0:
            raise ValueError("max_travel_minutes must be positive")
        if self.resolved_origin is not None and self.resolved_origin.raw_location != self.origin:
            raise ValueError("resolved origin raw_location must match participant origin")


@dataclass(frozen=True, slots=True)
class Weather:
    condition: str
    temperature_c: float
    precipitation_probability: float = 0.0
    warning: str | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.precipitation_probability <= 1.0:
            raise ValueError("precipitation_probability must be between 0 and 1")

    @property
    def is_adverse(self) -> bool:
        condition = self.condition.lower()
        wet = self.precipitation_probability >= 0.5 or any(
            token in condition for token in ("rain", "storm", "snow", "雨", "雪")
        )
        return wet or self.temperature_c >= 33.0 or self.temperature_c <= 2.0 or bool(self.warning)


@dataclass(frozen=True, slots=True)
class RouteEstimate:
    travel_minutes: int
    transfers: int
    outdoor_walk_meters: int | None
    available: bool = True
    source: str = "mock"
    transit_modes: tuple[str, ...] = ()
    mode: TravelMode = "metro"
    distance_meters: int | None = None
    walking_distance_meters: int | None = None
    estimated_cost_yuan: float | None = None
    cost_source: str | None = None

    def __post_init__(self) -> None:
        if self.travel_minutes < 0 or self.transfers < 0:
            raise ValueError("route metrics cannot be negative")
        for value in (self.outdoor_walk_meters, self.distance_meters, self.walking_distance_meters):
            if value is not None and value < 0:
                raise ValueError("route distance metrics cannot be negative")
        if self.estimated_cost_yuan is not None and self.estimated_cost_yuan < 0:
            raise ValueError("estimated route cost cannot be negative")
        if self.mode not in {"metro", "taxi"}:
            raise ValueError("route mode must be metro or taxi")
        if self.mode == "taxi" and self.transfers:
            raise ValueError("taxi routes cannot have transfers")


@dataclass(frozen=True, slots=True)
class AreaProfile:
    name: str
    district: str
    nearest_station: str
    price_floor_per_person: int
    price_ceiling_per_person: int
    restaurant_density: float
    sheltered_access_score: float
    station_to_indoor_walk_meters: int
    cuisines: tuple[str, ...] = ()
    backup_area: str | None = None
    official_tier: str = "meal_hub"
    planning_phase: str = "not_applicable"
    planning_source: str | None = None
    aliases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.price_floor_per_person < 0 or self.price_ceiling_per_person < self.price_floor_per_person:
            raise ValueError("invalid area price range")
        if not 0.0 <= self.restaurant_density <= 1.0:
            raise ValueError("restaurant_density must be between 0 and 1")
        if not 0.0 <= self.sheltered_access_score <= 1.0:
            raise ValueError("sheltered_access_score must be between 0 and 1")
        if self.station_to_indoor_walk_meters < 0:
            raise ValueError("station_to_indoor_walk_meters cannot be negative")
        if self.official_tier not in {"municipal", "regional", "meal_hub"}:
            raise ValueError("official_tier must be municipal, regional, or meal_hub")
        if self.planning_phase not in {"current", "long_term", "not_applicable"}:
            raise ValueError("invalid planning_phase")
        object.__setattr__(self, "cuisines", _normalized(self.cuisines))
        object.__setattr__(self, "aliases", _normalized(self.aliases))


@dataclass(frozen=True, slots=True)
class AreaCandidate:
    profile: AreaProfile
    routes: Mapping[str, RouteEstimate]

    def __post_init__(self) -> None:
        object.__setattr__(self, "routes", MappingProxyType(dict(self.routes)))


@dataclass(frozen=True, slots=True)
class PlanningRequest:
    participants: tuple[Participant, ...]
    meeting_at: datetime | None
    budget_per_person: int | None
    weather: Weather | None
    preferred_cuisines: tuple[str, ...] = ()
    excluded_cuisines: tuple[str, ...] = ()
    max_outdoor_walk_meters: int | None = None
    target_date: date | None = None
    time_hint: str | None = None

    def __post_init__(self) -> None:
        if not 2 <= len(self.participants) <= 10:
            raise ValueError("FairMeet supports groups of 2 to 10 people")
        names = [participant.name for participant in self.participants]
        if len(names) != len(set(names)):
            raise ValueError("participant names must be unique")
        if self.budget_per_person is not None and self.budget_per_person <= 0:
            raise ValueError("budget_per_person must be positive")
        if self.max_outdoor_walk_meters is not None and self.max_outdoor_walk_meters <= 0:
            raise ValueError("max_outdoor_walk_meters must be positive")
        object.__setattr__(self, "preferred_cuisines", _normalized(self.preferred_cuisines))
        object.__setattr__(self, "excluded_cuisines", _normalized(self.excluded_cuisines))

    @property
    def effective_outdoor_limit(self) -> int | None:
        return self.max_outdoor_walk_meters
