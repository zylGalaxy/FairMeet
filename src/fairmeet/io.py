"""JSON boundary for the deterministic ranking core."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from typing import Any

from .catalog import get_area
from .models import (
    AreaCandidate,
    MetroAccess,
    Participant,
    PlanningRequest,
    ResolvedOrigin,
    RouteEstimate,
    TravelPreference,
    Weather,
)
from .ranker import RankingResult


def parse_payload(payload: dict[str, Any]) -> tuple[PlanningRequest, tuple[AreaCandidate, ...]]:
    request_data = payload["request"]
    weather_data = request_data.get("weather")
    request = PlanningRequest(
        participants=tuple(_participant(item) for item in request_data["participants"]),
        meeting_at=datetime.fromisoformat(request_data["meeting_at"]) if request_data.get("meeting_at") else None,
        budget_per_person=int(request_data["budget_per_person"]) if request_data.get("budget_per_person") is not None else None,
        weather=Weather(**weather_data) if weather_data is not None else None,
        preferred_cuisines=tuple(request_data.get("preferred_cuisines", ())),
        excluded_cuisines=tuple(request_data.get("excluded_cuisines", ())),
        max_outdoor_walk_meters=(int(request_data["max_outdoor_walk_meters"])
                                 if request_data.get("max_outdoor_walk_meters") is not None else None),
        target_date=date.fromisoformat(request_data["target_date"]) if request_data.get("target_date") else None,
        time_hint=request_data.get("time_hint"),
    )
    candidates = tuple(
        AreaCandidate(
            profile=get_area(item["area"]),
            routes={name: RouteEstimate(**route) for name, route in item["routes"].items()},
        )
        for item in payload["candidates"]
    )
    return request, candidates


def _participant(item: dict[str, Any]) -> Participant:
    payload = dict(item)
    travel = payload.get("travel")
    if isinstance(travel, dict):
        payload["travel"] = TravelPreference(**travel)
    origin = payload.get("resolved_origin")
    if isinstance(origin, dict):
        origin = dict(origin)
        metro = origin.get("metro_access")
        if isinstance(metro, dict):
            origin["metro_access"] = MetroAccess(**metro)
        payload["resolved_origin"] = ResolvedOrigin(**origin)
    return Participant(**payload)


def result_to_dict(result: RankingResult) -> dict[str, Any]:
    return {
        "ranked": [asdict(item) for item in result.ranked],
        "rejected": [asdict(item) for item in result.rejected],
    }
