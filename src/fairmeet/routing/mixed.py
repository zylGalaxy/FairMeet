"""Provider-independent metro/taxi route switching for resolved points."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from ..models import Participant, RouteEstimate
from ..providers import GeoPoint, ProviderResponse, TransitMatrix


class PointMetroProvider(Protocol):
    def route_matrix_points(
        self,
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
    ) -> ProviderResponse[TransitMatrix]: ...


class PointTaxiProvider(Protocol):
    def route_matrix_points(
        self,
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
        *,
        departure_at: datetime,
    ) -> ProviderResponse[TransitMatrix]: ...


class MixedModeRouter:
    """Route each participant only with their explicit/default mode policy."""

    def __init__(self, metro: PointMetroProvider, taxi: PointTaxiProvider) -> None:
        self.metro = metro
        self.taxi = taxi
        self.last_response: ProviderResponse[TransitMatrix] | None = None

    def route_matrix(
        self,
        participants: tuple[Participant, ...],
        origins: dict[str, GeoPoint],
        destinations: dict[str, GeoPoint],
        *,
        departure_at: datetime,
    ) -> ProviderResponse[TransitMatrix]:
        missing = [item.name for item in participants if item.name not in origins]
        if missing:
            raise ValueError(f"missing resolved coordinates for {', '.join(missing)}")
        matrix: dict[tuple[str, str], RouteEstimate] = {}
        fetched_at = None

        for mode in ("metro", "taxi"):
            selected = {
                item.name: origins[item.name]
                for item in participants
                if item.travel.primary_mode == mode
            }
            if not selected:
                continue
            response = (
                self.metro.route_matrix_points(selected, destinations)
                if mode == "metro"
                else self.taxi.route_matrix_points(
                    selected, destinations, departure_at=departure_at
                )
            )
            fetched_at = response.fetched_at if fetched_at is None else max(fetched_at, response.fetched_at)
            if not response.usable:
                return ProviderResponse(
                    response.status,
                    None,
                    "mixed-mode-router",
                    response.fetched_at,
                    error=f"{mode} provider: {response.error or response.status}",
                )
            matrix.update(response.data)

        # A fallback is used only when it was explicitly represented in the
        # participant policy; default metro users never silently become taxi.
        for participant in participants:
            fallback = participant.travel.fallback_mode
            if fallback is None:
                continue
            unavailable = {
                destination: point
                for destination, point in destinations.items()
                if not matrix[(participant.name, destination)].available
            }
            if not unavailable:
                continue
            origin = {participant.name: origins[participant.name]}
            response = (
                self.metro.route_matrix_points(origin, unavailable)
                if fallback == "metro"
                else self.taxi.route_matrix_points(
                    origin, unavailable, departure_at=departure_at
                )
            )
            fetched_at = max(fetched_at, response.fetched_at) if fetched_at else response.fetched_at
            if response.usable:
                matrix.update(response.data)

        if fetched_at is None:
            raise ValueError("at least one participant is required")
        result = ProviderResponse(
            "success", matrix, "mixed-mode-router", fetched_at
        )
        self.last_response = result
        return result
