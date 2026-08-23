"""Compose the local L1 shortlist with the deterministic area ranker."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .cache.l1_metro import MetroL1Cache
from .models import AreaCandidate, AreaProfile, PlanningRequest, RouteEstimate
from .providers import GeoPoint
from .ranker import RankingPolicy, RankingResult, rank_areas
from .routing.metro_graph import MetroGraph
from .routing.mixed import MixedModeRouter
from .routing.shortlist import AreaAnchor, shortlist_areas


@dataclass(frozen=True, slots=True)
class MixedAreaAnchor:
    profile: AreaProfile
    metro_station: str
    point: GeoPoint


def rank_with_l1(
    request: PlanningRequest,
    graph: MetroGraph,
    cache: MetroL1Cache,
    participant_stations: Mapping[str, str],
    areas: Sequence[AreaProfile],
    *,
    top_k: int = 5,
    policy: RankingPolicy | None = None,
) -> RankingResult:
    """Shortlist areas locally, then apply normal hard constraints and scoring.

    ``participant_stations`` is produced by the geocoding/nearest-station step;
    this function deliberately does not make network calls or infer addresses.
    L1 routes provide time and transfer estimates only. Walking is left at zero
    so the ranker still adds the catalog area's station-to-indoor estimate.
    """

    missing = [participant.name for participant in request.participants if participant.name not in participant_stations]
    if missing:
        raise ValueError(f"missing metro station for {', '.join(missing)}")

    anchors = tuple(
        AreaAnchor(area_id=area.name, name=area.name, stations=(area.nearest_station,))
        for area in areas
    )
    station_names = tuple(participant_stations[participant.name] for participant in request.participants)
    shortlist = shortlist_areas(graph, cache, station_names, anchors, top_k=top_k)
    profiles = {area.name.casefold(): area for area in areas}
    candidates: list[AreaCandidate] = []
    for item in shortlist:
        profile = profiles.get(item.area.casefold())
        if profile is None:
            continue
        routes = {
            participant.name: RouteEstimate(
                travel_minutes=item.routes[participant_stations[participant.name]].estimated_minutes,
                transfers=item.routes[participant_stations[participant.name]].transfers,
                outdoor_walk_meters=0,
                source="l1-metro",
            )
            for participant in request.participants
        }
        candidates.append(AreaCandidate(profile, routes))
    return rank_areas(tuple(candidates), request, policy)


def rank_mixed_with_l1(
    request: PlanningRequest,
    graph: MetroGraph,
    cache: MetroL1Cache,
    participant_stations: Mapping[str, str],
    participant_points: Mapping[str, GeoPoint],
    areas: Sequence[MixedAreaAnchor],
    router: MixedModeRouter,
    *,
    top_k: int = 5,
    policy: RankingPolicy | None = None,
) -> RankingResult:
    """Shortlist on explicit/default metro riders, then live-route every mode.

    Taxi riders remain in the final fairness matrix but do not need a metro
    station for candidate generation. At least one metro rider is required in
    this first mixed-mode milestone; taxi-only groups need a separate spatial
    candidate generator.
    """

    stations = dict(participant_stations)
    points = dict(participant_points)
    for participant in request.participants:
        resolved = participant.resolved_origin
        if resolved is None:
            continue
        if resolved.has_coordinates:
            points.setdefault(
                participant.name,
                GeoPoint(resolved.latitude, resolved.longitude),
            )
        metro = resolved.metro_access
        if metro is not None and metro.usable and metro.nearest_station:
            stations.setdefault(participant.name, metro.nearest_station)

    metro_participants = tuple(
        item for item in request.participants if item.travel.primary_mode == "metro"
    )
    if not metro_participants:
        raise ValueError("mixed L1 planning requires at least one metro participant")
    missing_stations = [
        item.name for item in metro_participants if item.name not in stations
    ]
    if missing_stations:
        raise ValueError(f"missing metro station for {', '.join(missing_stations)}")
    missing_points = [
        item.name for item in request.participants if item.name not in points
    ]
    if missing_points:
        raise ValueError(f"missing resolved coordinates for {', '.join(missing_points)}")

    local_anchors = tuple(
        AreaAnchor(item.profile.name, item.profile.name, (item.metro_station,))
        for item in areas
    )
    shortlist = shortlist_areas(
        graph,
        cache,
        tuple(stations[item.name] for item in metro_participants),
        local_anchors,
        top_k=top_k,
    )
    area_by_name = {item.profile.name: item for item in areas}
    destinations = {
        item.area: area_by_name[item.area].point for item in shortlist
    }
    response = router.route_matrix(
        request.participants,
        points,
        destinations,
        departure_at=request.meeting_at,
    )
    if not response.usable:
        raise RuntimeError(response.error or "mixed route provider unavailable")
    candidates = tuple(
        AreaCandidate(
            area_by_name[item.area].profile,
            {
                participant.name: response.data[(participant.name, item.area)]
                for participant in request.participants
            },
        )
        for item in shortlist
    )
    return rank_areas(candidates, request, policy)
