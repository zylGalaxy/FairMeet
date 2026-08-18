"""FairMeet domain package."""

from .models import (
    AreaCandidate,
    AreaProfile,
    Participant,
    PlanningRequest,
    RouteEstimate,
    Weather,
)
from .catalog import MEAL_HUBS, PLANNING_CENTERS
from .ranker import RankingPolicy, RankingResult, rank_areas
from .providers import (
    GeoPoint,
    GeocodingProvider,
    POI,
    POIProvider,
    ProviderResponse,
    ProviderStatus,
    TransitMatrix,
    TransitMatrixProvider,
    WeatherProvider,
)

__all__ = [
    "AreaCandidate",
    "AreaProfile",
    "MEAL_HUBS",
    "Participant",
    "PlanningRequest",
    "PLANNING_CENTERS",
    "RankingPolicy",
    "RankingResult",
    "RouteEstimate",
    "Weather",
    "rank_areas",
    "GeoPoint",
    "GeocodingProvider",
    "POI",
    "POIProvider",
    "ProviderResponse",
    "ProviderStatus",
    "TransitMatrix",
    "TransitMatrixProvider",
    "WeatherProvider",
]
