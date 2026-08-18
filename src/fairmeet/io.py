"""JSON boundary for the deterministic ranking core."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Any

from .catalog import get_area
from .models import AreaCandidate, Participant, PlanningRequest, RouteEstimate, Weather
from .ranker import RankingResult


def parse_payload(payload: dict[str, Any]) -> tuple[PlanningRequest, tuple[AreaCandidate, ...]]:
    request_data = payload["request"]
    weather_data = request_data["weather"]
    request = PlanningRequest(
        participants=tuple(Participant(**item) for item in request_data["participants"]),
        meeting_at=datetime.fromisoformat(request_data["meeting_at"]),
        budget_per_person=int(request_data["budget_per_person"]),
        weather=Weather(**weather_data),
        preferred_cuisines=tuple(request_data.get("preferred_cuisines", ())),
        excluded_cuisines=tuple(request_data.get("excluded_cuisines", ())),
        max_outdoor_walk_meters=int(request_data.get("max_outdoor_walk_meters", 800)),
    )
    candidates = tuple(
        AreaCandidate(
            profile=get_area(item["area"]),
            routes={name: RouteEstimate(**route) for name, route in item["routes"].items()},
        )
        for item in payload["candidates"]
    )
    return request, candidates


def result_to_dict(result: RankingResult) -> dict[str, Any]:
    return {
        "ranked": [asdict(item) for item in result.ranked],
        "rejected": [asdict(item) for item in result.rejected],
    }

