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
    cuisine_bonus: float = 9.0
    density_bonus: float = 7.0
    normal_shelter_bonus: float = 2.0
    adverse_shelter_bonus: float = 10.0


@dataclass(frozen=True, slots=True)
class RankedArea:
    area: str
    score: float
    max_travel_minutes: int
    average_travel_minutes: float
    travel_spread_minutes: int
    average_transfers: float
    max_outdoor_walk_meters: int
    cuisine_coverage: float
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
    if profile.price_floor_per_person > request.budget_per_person:
        reasons.append(
            f"price floor {profile.price_floor_per_person} exceeds budget {request.budget_per_person}"
        )

    usable_cuisines = set(profile.cuisines) - set(request.excluded_cuisines)
    if profile.cuisines and not usable_cuisines:
        reasons.append("all catalog cuisines are excluded")

    outdoor_limit = request.effective_outdoor_limit
    for participant in request.participants:
        route = candidate.routes.get(participant.name)
        if route is None:
            reasons.append(f"missing route for {participant.name}")
            continue
        if not route.available:
            reasons.append(f"route unavailable for {participant.name}")
            continue
        if route.travel_minutes > participant.max_travel_minutes:
            reasons.append(
                f"{participant.name} travel {route.travel_minutes} exceeds {participant.max_travel_minutes} minutes"
            )
        total_outdoor = route.outdoor_walk_meters + profile.station_to_indoor_walk_meters
        if total_outdoor > outdoor_limit:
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
        route.outdoor_walk_meters + candidate.profile.station_to_indoor_walk_meters
        for route in routes
    ]

    maximum = max(travel)
    average = fmean(travel)
    spread = maximum - min(travel)
    average_transfers = fmean(transfers)
    max_outdoor = max(outdoor)

    preferred = set(request.preferred_cuisines)
    usable = set(candidate.profile.cuisines) - set(request.excluded_cuisines)
    cuisine_coverage = len(preferred & usable) / len(preferred) if preferred else 1.0
    shelter_weight = (
        policy.adverse_shelter_bonus if request.weather.is_adverse else policy.normal_shelter_bonus
    )

    breakdown = {
        "base": 100.0,
        "max_travel_penalty": -maximum * policy.max_travel_weight,
        "average_travel_penalty": -average * policy.average_travel_weight,
        "travel_spread_penalty": -spread * policy.travel_spread_weight,
        "transfer_penalty": -average_transfers * policy.transfer_weight,
        "outdoor_penalty": -(max_outdoor / 100.0) * policy.outdoor_per_100m_weight,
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
        cuisine_coverage=round(cuisine_coverage, 2),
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

    ranked.sort(key=lambda item: (-item.score, item.area))
    rejected.sort(key=lambda item: item.area)
    return RankingResult(tuple(ranked), tuple(rejected))

