"""Core immutable domain models for area selection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Mapping


def _normalized(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip().lower() for value in values if value.strip()))


@dataclass(frozen=True, slots=True)
class Participant:
    name: str
    origin: str
    max_travel_minutes: int = 75

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.origin.strip():
            raise ValueError("participant name and origin are required")
        if self.max_travel_minutes <= 0:
            raise ValueError("max_travel_minutes must be positive")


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
            token in condition for token in ("rain", "storm", "snow")
        )
        return wet or self.temperature_c >= 33.0 or self.temperature_c <= 2.0 or bool(self.warning)


@dataclass(frozen=True, slots=True)
class RouteEstimate:
    travel_minutes: int
    transfers: int
    outdoor_walk_meters: int
    available: bool = True
    source: str = "mock"

    def __post_init__(self) -> None:
        if self.travel_minutes < 0 or self.transfers < 0 or self.outdoor_walk_meters < 0:
            raise ValueError("route metrics cannot be negative")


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
    meeting_at: datetime
    budget_per_person: int
    weather: Weather
    preferred_cuisines: tuple[str, ...] = ()
    excluded_cuisines: tuple[str, ...] = ()
    max_outdoor_walk_meters: int = 800

    def __post_init__(self) -> None:
        if not 3 <= len(self.participants) <= 10:
            raise ValueError("FairMeet supports groups of 3 to 10 people")
        names = [participant.name for participant in self.participants]
        if len(names) != len(set(names)):
            raise ValueError("participant names must be unique")
        if self.budget_per_person <= 0:
            raise ValueError("budget_per_person must be positive")
        if self.max_outdoor_walk_meters <= 0:
            raise ValueError("max_outdoor_walk_meters must be positive")
        object.__setattr__(self, "preferred_cuisines", _normalized(self.preferred_cuisines))
        object.__setattr__(self, "excluded_cuisines", _normalized(self.excluded_cuisines))

    @property
    def effective_outdoor_limit(self) -> int:
        return min(self.max_outdoor_walk_meters, 400) if self.weather.is_adverse else self.max_outdoor_walk_meters
