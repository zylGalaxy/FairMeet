"""One sanitized mixed Metro/Taxi planning-stage calibration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Protocol, Sequence

from ..cache.l1_metro import MetroL1Cache
from ..extraction import ExtractedConstraints, FixtureChatExtractor
from ..models import (
    MetroAccess,
    Participant,
    PlanningRequest,
    ResolvedOrigin,
    TravelPreference,
    Weather,
)
from ..planner import MixedAreaAnchor, rank_mixed_with_l1
from ..providers import AreaPOIProvider, GeoPoint, GeocodingProvider
from ..qq import QQContext
from ..restaurant import SelectedAreasRestaurantRequest, select_restaurants_for_areas
from ..routing.metro_graph import MetroGraph
from ..routing.mixed import MixedModeRouter


class UsageReporter(Protocol):
    def summary(self) -> dict[str, Any]: ...


def run_mixed_live_case(
    context: QQContext,
    *,
    cache: MetroL1Cache,
    geocoder: GeocodingProvider,
    router: MixedModeRouter,
    poi_provider: AreaPOIProvider,
    usage: UsageReporter,
    areas: Sequence[MixedAreaAnchor],
    weather: Weather,
    top_k: int = 3,
    restaurant_limit: int = 3,
    restaurant_query: str = "餐厅",
    metro_access_threshold_meters: int = 1200,
) -> dict[str, Any]:
    """Execute chat -> mixed live routes -> approved Top-1 -> restaurant POI.

    The caller is responsible for using a sanitized chat. This report omits
    coordinates, addresses, phone numbers, provider IDs, request URLs, and API
    keys. The controlled calibration explicitly approves the live Top-1 only
    after ranking; this is not an automatic QQ send or a production vote.
    """

    if not 1 <= top_k <= 5 or restaurant_limit <= 0:
        raise ValueError("top_k must be 1-5 and restaurant_limit must be positive")
    if metro_access_threshold_meters <= 0:
        raise ValueError("metro access threshold must be positive")

    constraints = FixtureChatExtractor().extract(context.to_conversation_context())
    _validate_case(constraints)
    assert constraints.meeting_at is not None and constraints.budget_per_person is not None

    participants: list[Participant] = []
    participant_stations: dict[str, str] = {}
    participant_points: dict[str, GeoPoint] = {}
    origin_evidence: list[dict[str, Any]] = []

    for extracted in constraints.participants:
        travel = TravelPreference(
            primary_mode=extracted.primary_mode,
            fallback_mode=extracted.fallback_mode,
            mode_policy=extracted.mode_policy,
            max_taxi_cost_yuan=extracted.max_taxi_cost_yuan,
            max_taxi_distance_km=extracted.max_taxi_distance_km,
        )
        if extracted.primary_mode == "metro":
            station = cache.resolve_station(extracted.station)
            point = GeoPoint(station.lat, station.lon)
            resolved = ResolvedOrigin(
                extracted.station,
                point.latitude,
                point.longitude,
                MetroAccess(station.name, "operating_snapshot", 0, True),
            )
            participant_stations[extracted.name] = station.name
            method = "l1_station_snapshot"
        else:
            geocoded = geocoder.geocode(extracted.station)
            if not geocoded.usable:
                raise RuntimeError(
                    f"taxi origin geocoding failed: {geocoded.error or geocoded.status}"
                )
            point = geocoded.data
            nearest, distance_km = cache.nearest_station(
                lon=point.longitude, lat=point.latitude
            )
            walking_meters = round(distance_km * 1000)
            if walking_meters <= metro_access_threshold_meters:
                raise ValueError(
                    "sanitized taxi origin unexpectedly has usable metro access "
                    f"({walking_meters} m <= {metro_access_threshold_meters} m)"
                )
            resolved = ResolvedOrigin(
                extracted.station,
                point.latitude,
                point.longitude,
                MetroAccess(
                    nearest.name,
                    "outside_walk_threshold",
                    walking_meters,
                    False,
                ),
            )
            method = "live_geocode"

        participant_points[extracted.name] = point
        participants.append(
            Participant(
                extracted.name,
                extracted.station,
                extracted.max_travel_minutes,
                resolved,
                travel,
            )
        )
        origin_evidence.append(
            {
                "participant_id": extracted.name,
                "origin_label": extracted.station,
                "resolution_method": method,
                "metro_access": asdict(resolved.metro_access),
            }
        )

    request = PlanningRequest(
        participants=tuple(participants),
        meeting_at=constraints.meeting_at,
        budget_per_person=constraints.budget_per_person,
        weather=weather,
        preferred_cuisines=constraints.preferred_cuisines,
        excluded_cuisines=constraints.excluded_cuisines,
        max_outdoor_walk_meters=constraints.max_outdoor_walk_meters,
    )
    ranking = rank_mixed_with_l1(
        request,
        MetroGraph.from_cache(cache),
        cache,
        participant_stations,
        participant_points,
        areas,
        router,
        top_k=top_k,
    )
    route_response = router.last_response
    if route_response is None or not route_response.usable:
        raise RuntimeError("mixed router did not retain a usable route response")

    base_report: dict[str, Any] = {
        "case_id": context.group_id,
        "scope": {
            "sanitized_public_landmarks": True,
            "fixed_weather_fixture": True,
            "automatic_qq_send": False,
            "model_evaluation": False,
            "top_k": top_k,
            "restaurant_limit": restaurant_limit,
            "metro_access_threshold_meters": metro_access_threshold_meters,
        },
        "participants": [_participant_record(item) for item in constraints.participants],
        "origin_resolution": origin_evidence,
        "route_matrix": {
            "source": route_response.source,
            "fetched_at": route_response.fetched_at.isoformat(),
            "mode_integrity": _mode_integrity(request.participants, route_response.data),
            "taxi_cost_sources": sorted(
                {
                    route.cost_source
                    for route in route_response.data.values()
                    if route.mode == "taxi" and route.cost_source
                }
            ),
            "taxi_fare_caveat": (
                "distance-only upper-bound estimate; not a ride-hailing quote; "
                "waiting and holiday surcharges are excluded"
            ),
        },
        "ranking": [asdict(item) for item in ranking.ranked],
        "rejected_areas": [asdict(item) for item in ranking.rejected],
        "amap_usage": usage.summary(),
    }
    if not ranking.ranked:
        base_report["status"] = "no_live_area"
        base_report["approval"] = None
        base_report["restaurants"] = []
        return base_report

    accepted_area = ranking.ranked[0].area
    area_by_name = {item.profile.name: item for item in areas}
    restaurant_result = select_restaurants_for_areas(
        poi_provider,
        {accepted_area: area_by_name[accepted_area].point},
        SelectedAreasRestaurantRequest(
            (accepted_area,),
            True,
            constraints.budget_per_person,
            len(constraints.participants),
            constraints.preferred_cuisines,
            constraints.excluded_cuisines,
            limit_per_area=restaurant_limit,
            query=restaurant_query,
        ),
    )
    base_report.update(
        {
            "status": "completed",
            "approval": {
                "area": accepted_area,
                "source": "controlled_calibration_explicit_top1",
            },
            "restaurants": [
                {
                    "area": group.area,
                    "provider_status": group.provider_status,
                    "source": group.source,
                    "fetched_at": group.fetched_at.isoformat(),
                    "recommendations": [
                        {
                            "name": item.poi.name,
                            "cuisines": list(item.poi.cuisines),
                            "price_per_person": item.poi.price_per_person,
                            "rating": item.poi.rating,
                            "distance_meters": item.poi.distance_meters,
                            "source": item.source,
                            "fetched_at": item.fetched_at.isoformat(),
                            "caveats": list(item.caveats),
                        }
                        for item in group.recommendations
                    ],
                    "rejected_count": len(group.rejected),
                }
                for group in restaurant_result.areas
            ],
            # POI is called after the initial route snapshot, so refresh usage.
            "amap_usage": usage.summary(),
        }
    )
    return base_report


def _validate_case(constraints: ExtractedConstraints) -> None:
    if constraints.missing_fields:
        raise ValueError("mixed live case is incomplete: " + "、".join(constraints.missing_fields))
    taxi = [item for item in constraints.participants if item.primary_mode == "taxi"]
    metro = [item for item in constraints.participants if item.primary_mode == "metro"]
    if len(taxi) != 1 or not 2 <= len(metro) <= 4:
        raise ValueError("mixed live case requires 2-4 Metro and exactly 1 Taxi participant")
    if taxi[0].mode_policy != "fixed" or not taxi[0].travel_evidence_message_ids:
        raise ValueError("Taxi participant requires explicit fixed-mode evidence")


def _participant_record(item: Any) -> dict[str, Any]:
    needs: dict[str, Any] = {"max_travel_minutes": item.max_travel_minutes}
    if item.primary_mode == "taxi" or item.fallback_mode == "taxi":
        needs.update(
            {
                "max_taxi_cost_yuan": item.max_taxi_cost_yuan,
                "max_taxi_distance_km": item.max_taxi_distance_km,
            }
        )
    return {
        "participant_id": item.name,
        "origin_label": item.station,
        "travel": {
            "primary_mode": item.primary_mode,
            "fallback_mode": item.fallback_mode,
            "mode_policy": item.mode_policy,
            "evidence_message_ids": list(item.travel_evidence_message_ids),
        },
        "needs": needs,
    }


def _mode_integrity(
    participants: tuple[Participant, ...],
    matrix: Any,
) -> bool:
    by_name = {item.name: item for item in participants}
    return all(
        route.mode
        in {
            by_name[name].travel.primary_mode,
            by_name[name].travel.fallback_mode,
        }
        for (name, _), route in matrix.items()
    )
