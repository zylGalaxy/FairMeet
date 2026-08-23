"""Small Sim-1K planning-stage calibration against opt-in live Amap data.

This module deliberately uses Hidden Space only as deterministic fixture input
for origin coordinates and constraints. It is not an extractor/model score.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from ..amap import AmapPOI, AmapTransit, AmapUsageMeter
from ..cache.l1_metro import MetroL1Cache
from ..catalog import get_area
from ..models import AreaCandidate, AreaProfile, Participant, PlanningRequest, Weather
from ..providers import GeoPoint
from ..ranker import rank_areas
from ..restaurant import RestaurantRequest, select_restaurants
from ..routing.metro_graph import MetroGraph
from ..routing.shortlist import AreaAnchor, shortlist_areas
from .sim_adapter import SimEvaluationCase


CUISINE_MAP = {
    "火锅": "hotpot",
    "日料": "japanese",
    "烧烤": "barbecue",
    "川菜": "sichuan",
    "本帮菜": "shanghainese",
    "素食": "vegetarian",
}


@dataclass(frozen=True, slots=True)
class CalibrationArea:
    profile: AreaProfile
    station_name: str
    poi_label: str


CALIBRATION_AREAS: tuple[CalibrationArea, ...] = (
    CalibrationArea(get_area("People's Square"), "人民广场", "人民广场"),
    CalibrationArea(get_area("徐家汇"), "徐家汇", "徐家汇"),
    CalibrationArea(get_area("Jing'an Temple"), "静安寺", "静安寺"),
    CalibrationArea(get_area("南京西路"), "南京西路", "南京西路"),
    CalibrationArea(get_area("中山公园"), "中山公园", "中山公园"),
    CalibrationArea(get_area("Dapuqiao"), "打浦桥", "打浦桥"),
    CalibrationArea(get_area("五角场"), "五角场", "五角场"),
    CalibrationArea(get_area("真如"), "真如", "真如"),
    CalibrationArea(get_area("莘庄"), "莘庄", "莘庄"),
    CalibrationArea(get_area("小陆家嘴-张杨路"), "陆家嘴", "陆家嘴"),
)


def select_calibration_cases(
    cases: Iterable[SimEvaluationCase],
    *,
    count: int = 10,
    participant_count: int = 3,
) -> tuple[SimEvaluationCase, ...]:
    """Select PLAN cases with category diversity and fixed group size."""

    eligible = [
        case
        for case in cases
        if case.gold.expected_action == "PLAN"
        and len(case.hidden_space.get("participants", ())) == participant_count
    ]
    selected: list[SimEvaluationCase] = []
    categories: set[str] = set()
    for case in eligible:
        if case.metadata.category not in categories:
            selected.append(case)
            categories.add(case.metadata.category)
            if len(selected) == count:
                return tuple(selected)
    for case in eligible:
        if case not in selected:
            selected.append(case)
            if len(selected) == count:
                return tuple(selected)
    if len(selected) < count:
        raise ValueError(f"only {len(selected)} eligible calibration cases; requested {count}")
    return tuple(selected)


def run_live_calibration(
    cases: Sequence[SimEvaluationCase],
    *,
    cache: MetroL1Cache,
    transit: AmapTransit,
    poi_provider: AmapPOI,
    usage: AmapUsageMeter,
    top_k: int = 3,
    restaurant_limit: int = 3,
) -> dict[str, Any]:
    """Execute local Top-K, live route reranking, and approved-area POI search."""

    graph = MetroGraph.from_cache(cache)
    areas_by_name = {item.profile.name: item for item in CALIBRATION_AREAS}
    anchors = tuple(
        AreaAnchor(item.profile.name, item.profile.name, (item.station_name,))
        for item in CALIBRATION_AREAS
    )
    results: list[dict[str, Any]] = []
    route_lookups = 0
    route_available = 0
    l1_live_top1_matches = 0
    restaurant_recommendations = 0
    poi_records = 0
    poi_records_with_price = 0

    for case in cases:
        fixture_participants = tuple(case.hidden_space["participants"])
        participant_names: list[str] = []
        participant_stations: list[str] = []
        origin_points: dict[str, GeoPoint] = {}
        participants: list[Participant] = []
        for raw in fixture_participants:
            name = str(raw["display_name"])
            canonical = raw["origin"]["canonical_station"]
            coordinates = raw["origin"].get("coordinates") or canonical["coordinates"]
            participant_names.append(name)
            participant_stations.append(str(canonical["name"]))
            origin_points[name] = GeoPoint(
                latitude=float(coordinates["lat"]), longitude=float(coordinates["lng"])
            )
            participants.append(Participant(name, str(raw["origin"]["raw_text"])))

        shortlist = shortlist_areas(
            graph, cache, participant_stations, anchors, top_k=top_k
        )
        if not shortlist:
            results.append({"sample_id": case.sample_id, "status": "no_l1_shortlist"})
            continue
        destination_points = {
            item.area: _station_point(cache, areas_by_name[item.area].station_name)
            for item in shortlist
        }
        live = transit.route_matrix_points(origin_points, destination_points)
        route_lookups += len(origin_points) * len(destination_points)
        route_available += sum(route.available for route in live.data.values()) if live.usable else 0

        constraints = case.hidden_space["group_constraints"]
        excluded = tuple(
            CUISINE_MAP.get(str(value), str(value).casefold())
            for value in constraints.get("excluded_cuisines", ())
        )
        preferred = tuple(
            CUISINE_MAP.get(str(value), str(value).casefold())
            for value in constraints.get("preferred_cuisines", ())
        )
        request = PlanningRequest(
            participants=tuple(participants),
            meeting_at=datetime.fromisoformat(str(constraints["target_time"])),
            budget_per_person=int(constraints["budget_max"]),
            weather=Weather("calibration fixture: clear", 25),
            preferred_cuisines=preferred,
            excluded_cuisines=excluded,
        )
        candidates = tuple(
            AreaCandidate(
                areas_by_name[item.area].profile,
                {name: live.data[(name, item.area)] for name in participant_names},
            )
            for item in shortlist
        )
        ranking = rank_areas(candidates, request)
        if not ranking.ranked:
            results.append(
                {
                    "sample_id": case.sample_id,
                    "category": case.metadata.category,
                    "status": "no_live_area",
                    "participants": participant_stations,
                    "budget_per_person": request.budget_per_person,
                    "l1_top_k": [item.area for item in shortlist],
                    "rejected": [asdict(item) for item in ranking.rejected],
                }
            )
            continue

        accepted_name = ranking.ranked[0].area
        if accepted_name == shortlist[0].area:
            l1_live_top1_matches += 1
        accepted = areas_by_name[accepted_name]
        query = _poi_query(case)
        poi_response = poi_provider.search_around(
            accepted.profile.name,
            _station_point(cache, accepted.station_name),
            query,
        )
        restaurants = select_restaurants(
            poi_response,
            RestaurantRequest(
                approved_area=accepted.profile.name,
                area_approved=True,
                budget_per_person=request.budget_per_person,
                group_size=len(participants),
                preferred_cuisines=preferred,
                excluded_cuisines=excluded,
                limit=restaurant_limit,
            ),
        )
        if poi_response.usable:
            poi_records += len(poi_response.data)
            poi_records_with_price += sum(
                item.price_per_person is not None for item in poi_response.data
            )
        restaurant_recommendations += len(restaurants.recommendations)
        results.append(
            {
                "sample_id": case.sample_id,
                "category": case.metadata.category,
                "status": "completed",
                "participants": participant_stations,
                "budget_per_person": request.budget_per_person,
                "l1_top_k": [item.area for item in shortlist],
                "live_ranking": [asdict(item) for item in ranking.ranked],
                "live_rejected": [asdict(item) for item in ranking.rejected],
                "approved_area": accepted_name,
                "area_approval": "calibration_explicit_auto_accept",
                "poi_status": poi_response.status,
                "poi_fetched_at": poi_response.fetched_at.isoformat(),
                "poi_count": len(poi_response.data) if poi_response.usable else 0,
                "restaurants": [
                    {
                        "name": item.poi.name,
                        "price_per_person": item.poi.price_per_person,
                        "rating": item.poi.rating,
                        "distance_meters": item.poi.distance_meters,
                        "source": item.source,
                        "fetched_at": item.fetched_at.isoformat(),
                        "caveats": list(item.caveats),
                    }
                    for item in restaurants.recommendations
                ],
            }
        )

    completed = sum(item["status"] == "completed" for item in results)
    return {
        "scope": {
            "dataset": "FairMeet-Sim-1K v0 test split",
            "samples": len(cases),
            "top_k": top_k,
            "restaurant_limit": restaurant_limit,
            "model_evaluation": False,
            "weather": "fixed clear fixture; no live weather calls",
        },
        "metrics": {
            "completed_samples": completed,
            "completion_rate": round(completed / len(cases), 4) if cases else 0.0,
            "route_matrix_lookups": route_lookups,
            "route_available": route_available,
            "route_unavailable": route_lookups - route_available,
            "route_cache_hits": transit.route_cache_hits,
            "local_proximity_routes": transit.local_proximity_routes,
            "live_route_api_calls": usage.summary()["by_endpoint"].get(
                "/v3/direction/transit/integrated", {}
            ).get("calls", 0),
            "l1_live_top1_matches": l1_live_top1_matches,
            "restaurant_recommendations": restaurant_recommendations,
            "no_live_area_samples": len(cases) - completed,
            "poi_searches": usage.summary()["by_endpoint"].get(
                "/v3/place/around", {}
            ).get("calls", 0),
            "poi_records": poi_records,
            "poi_records_with_price": poi_records_with_price,
            "poi_price_coverage": round(poi_records_with_price / poi_records, 4)
            if poi_records
            else 0.0,
        },
        "amap_usage": usage.summary(),
        "quota_note": (
            "This report counts calls emitted by this run. Amap account-wide daily used/remaining quota "
            "is not returned by these endpoints and must be checked in the Amap console."
        ),
        "samples": results,
    }


def _station_point(cache: MetroL1Cache, station_name: str) -> GeoPoint:
    station = cache.resolve_station(station_name)
    return GeoPoint(latitude=station.lat, longitude=station.lon)


def _poi_query(case: SimEvaluationCase) -> str:
    preferred = case.hidden_space["group_constraints"].get("preferred_cuisines", ())
    return str(preferred[0]) if preferred else "餐厅"
