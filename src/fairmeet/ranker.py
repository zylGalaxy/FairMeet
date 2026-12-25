"""Deterministic hard-constraint filtering and area ranking."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean

from .models import AreaCandidate, PlanningRequest, RouteEstimate


@dataclass(frozen=True, slots=True)
class RankingPolicy:
    max_travel_weight: float = 0.55
    average_travel_weight: float = 0.20
    travel_spread_weight: float = 0.20
    transfer_weight: float = 3.0
    outdoor_per_100m_weight: float = 1.2
    total_walk_per_100m_weight: float = 0.35
    cuisine_bonus: float = 9.0
    density_bonus: float = 7.0
    normal_shelter_bonus: float = 2.0
    adverse_shelter_bonus: float = 10.0


@dataclass(frozen=True, slots=True)
class ParticipantRouteSummary:
    participant_id: str
    mode: str
    travel_minutes: int
    distance_meters: int | None
    transfers: int
    total_walk_meters: int
    known_outdoor_walk_meters: int
    estimated_cost_yuan: float | None
    source: str


@dataclass(frozen=True, slots=True)
class RankedArea:
    area: str
    score: float
    max_travel_minutes: int
    average_travel_minutes: float
    travel_spread_minutes: int
    average_transfers: float
    max_outdoor_walk_meters: int
    max_total_walk_meters: int
    taxi_rider_count: int
    max_taxi_cost_yuan: float
    average_taxi_cost_yuan: float
    max_taxi_distance_meters: int
    cuisine_coverage: float
    participant_routes: tuple[ParticipantRouteSummary, ...]
    breakdown: dict[str, float]


@dataclass(frozen=True, slots=True)
class RejectedArea:
    area: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RankingResult:
    ranked: tuple[RankedArea, ...]
    rejected: tuple[RejectedArea, ...]


def _rejection_reasons(candidate: AreaCandidate, request: PlanningRequest) -> list[str]:
    profile = candidate.profile
    reasons: list[str] = []
    # Catalog price ranges and cuisine tags are incomplete heuristics. Only
    # actual restaurant records can establish budget/cuisine violations.
    outdoor_limit = request.effective_outdoor_limit
    for participant in request.participants:
        route = candidate.routes.get(participant.name)
        if route is None:
            reasons.append(f"missing route for {participant.name}")
            continue
        if not route.available:
            reasons.append(f"route unavailable for {participant.name}")
            continue
        if participant.max_travel_minutes is not None and route.travel_minutes > participant.max_travel_minutes:
            reasons.append(
                f"{participant.name} travel {route.travel_minutes} exceeds {participant.max_travel_minutes} minutes"
            )
        allowed_modes = {participant.travel.primary_mode}
        if participant.travel.fallback_mode is not None:
            allowed_modes.add(participant.travel.fallback_mode)
        if route.mode not in allowed_modes:
            reasons.append(
                f"{participant.name} route mode {route.mode} violates {participant.travel.mode_policy} "
                f"preference {participant.travel.primary_mode}"
            )
        if route.mode == "taxi":
            if route.estimated_cost_yuan is None:
                reasons.append(f"missing taxi cost estimate for {participant.name}")
            elif (participant.travel.max_taxi_cost_yuan is not None
                  and route.estimated_cost_yuan > participant.travel.max_taxi_cost_yuan):
                reasons.append(
                    f"{participant.name} taxi cost {route.estimated_cost_yuan:g} exceeds "
                    f"{participant.travel.max_taxi_cost_yuan:g} yuan"
                )
            if route.distance_meters is None:
                reasons.append(f"missing taxi distance estimate for {participant.name}")
            elif (participant.travel.max_taxi_distance_km is not None
                  and route.distance_meters > participant.travel.max_taxi_distance_km * 1000):
                reasons.append(
                    f"{participant.name} taxi distance {route.distance_meters / 1000:g} exceeds "
                    f"{participant.travel.max_taxi_distance_km:g} km"
                )
        # Only provider-backed outdoor exposure is hard constrained. Amap's
        # total walking distance is tracked separately because it can include
        # station/transfer walking.
        total_outdoor = (route.outdoor_walk_meters or 0) + profile.station_to_indoor_walk_meters
        if outdoor_limit is not None and total_outdoor > outdoor_limit:
            reasons.append(
                f"{participant.name} outdoor walk {total_outdoor} exceeds {outdoor_limit} meters"
            )
    return reasons


def _score(
    candidate: AreaCandidate,
    request: PlanningRequest,
    policy: RankingPolicy,
) -> RankedArea:
    routes: list[RouteEstimate] = [candidate.routes[p.name] for p in request.participants]
    travel = [route.travel_minutes for route in routes]
    transfers = [route.transfers for route in routes]
    outdoor = [
        (route.outdoor_walk_meters or 0) + candidate.profile.station_to_indoor_walk_meters
        for route in routes
    ]
    total_walk = [
        (route.walking_distance_meters if route.walking_distance_meters is not None else (route.outdoor_walk_meters or 0))
        + candidate.profile.station_to_indoor_walk_meters
        for route in routes
    ]
    taxi_costs = [route.estimated_cost_yuan for route in routes if route.mode == "taxi" and route.estimated_cost_yuan is not None]
    taxi_distances = [route.distance_meters for route in routes if route.mode == "taxi" and route.distance_meters is not None]

    maximum = max(travel)
    average = fmean(travel)
    spread = maximum - min(travel)
    average_transfers = fmean(transfers)
    max_outdoor = max(outdoor)
    max_total_walk = max(total_walk)
    participant_routes = tuple(
        ParticipantRouteSummary(
            participant_id=participant.name,
            mode=route.mode,
            travel_minutes=route.travel_minutes,
            distance_meters=route.distance_meters,
            transfers=route.transfers,
            total_walk_meters=total_walk[index],
            known_outdoor_walk_meters=outdoor[index],
            estimated_cost_yuan=route.estimated_cost_yuan,
            source=route.source,
        )
        for index, (participant, route) in enumerate(zip(request.participants, routes))
    )

    preferred = set(request.preferred_cuisines)
    usable = set(candidate.profile.cuisines) - set(request.excluded_cuisines)
    cuisine_coverage = len(preferred & usable) / len(preferred) if preferred else 1.0
    shelter_weight = (
        policy.adverse_shelter_bonus
        if request.weather is not None and request.weather.is_adverse
        else policy.normal_shelter_bonus
    )

    breakdown = {
        "base": 100.0,
        "max_travel_penalty": -maximum * policy.max_travel_weight,
        "average_travel_penalty": -average * policy.average_travel_weight,
        "travel_spread_penalty": -spread * policy.travel_spread_weight,
        "transfer_penalty": -average_transfers * policy.transfer_weight,
        "outdoor_penalty": -(max_outdoor / 100.0) * policy.outdoor_per_100m_weight,
        "total_walking_penalty": -(max_total_walk / 100.0) * policy.total_walk_per_100m_weight,
        "cuisine_bonus": cuisine_coverage * policy.cuisine_bonus,
        "density_bonus": candidate.profile.restaurant_density * policy.density_bonus,
        "shelter_bonus": candidate.profile.sheltered_access_score * shelter_weight,
    }
    score = max(0.0, min(100.0, sum(breakdown.values())))
    return RankedArea(
        area=candidate.profile.name,
        score=round(score, 2),
        max_travel_minutes=maximum,
        average_travel_minutes=round(average, 2),
        travel_spread_minutes=spread,
        average_transfers=round(average_transfers, 2),
        max_outdoor_walk_meters=max_outdoor,
        max_total_walk_meters=max_total_walk,
        taxi_rider_count=sum(route.mode == "taxi" for route in routes),
        max_taxi_cost_yuan=round(max(taxi_costs, default=0.0), 2),
        average_taxi_cost_yuan=round(fmean(taxi_costs), 2) if taxi_costs else 0.0,
        max_taxi_distance_meters=max(taxi_distances, default=0),
        cuisine_coverage=round(cuisine_coverage, 2),
        participant_routes=participant_routes,
        breakdown={key: round(value, 2) for key, value in breakdown.items()},
    )


def rank_areas(
    candidates: tuple[AreaCandidate, ...],
    request: PlanningRequest,
    policy: RankingPolicy | None = None,
) -> RankingResult:
    """Filter hard violations, score survivors, and sort deterministically."""
    effective_policy = policy or RankingPolicy()
    ranked: list[RankedArea] = []
    rejected: list[RejectedArea] = []

    for candidate in candidates:
        reasons = _rejection_reasons(candidate, request)
        if reasons:
            rejected.append(RejectedArea(candidate.profile.name, tuple(reasons)))
        else:
            ranked.append(_score(candidate, request, effective_policy))

    ranked.sort(
        key=lambda item: (
            -item.score,
            item.max_travel_minutes,
            item.average_travel_minutes,
            item.max_taxi_cost_yuan,
            item.average_taxi_cost_yuan,
            item.max_taxi_distance_meters,
            item.area,
        )
    )
    rejected.sort(key=lambda item: item.area)
    return RankingResult(tuple(ranked), tuple(rejected))
