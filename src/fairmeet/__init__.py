"""FairMeet domain package."""

from .models import (
    AreaCandidate,
    AreaProfile,
    MetroAccess,
    Participant,
    PlanningRequest,
    ResolvedOrigin,
    RouteEstimate,
    TravelPreference,
    Weather,
)
from .catalog import MEAL_HUBS, PLANNING_CENTERS
from .ranker import RankingPolicy, RankingResult, rank_areas
from .providers import (
    AreaPOIProvider,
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
from .amap import (
    AmapConfig,
    AmapDriving,
    AmapGeocoder,
    AmapPOI,
    AmapTransit,
    AmapUsageMeter,
    AmapWeather,
    ShanghaiTaxiFarePolicy,
)
from .cache.l1_metro import MetroL1Cache
from .routing.metro_graph import MetroGraph, MetroRoute
from .routing.shortlist import AreaAnchor, MetroShortlistItem, shortlist_areas
from .routing.mixed import MixedModeRouter
from .planner import MixedAreaAnchor, rank_mixed_with_l1, rank_with_l1
from .qq import QQContext, QQMessage
from .conversation import ConversationContext, ConversationMessage
from .qq import QQAdapter
from .shadow import QQShadowRuntime, ShadowResult
from .restaurant import (
    AreaRestaurantGroup,
    AreaApprovalRequired,
    RestaurantRecommendation,
    RestaurantRequest,
    RestaurantResult,
    SelectedAreasRestaurantRequest,
    SelectedAreasRestaurantResult,
    select_restaurants,
    select_restaurants_for_areas,
)
from .coordinator import (
    PlanningCoordinator,
    PlanningStateError,
    RankedAreaSelection,
    RankingState,
    RestaurantDraftState,
)

__all__ = [
    "AreaCandidate",
    "AreaProfile",
    "MetroAccess",
    "MEAL_HUBS",
    "Participant",
    "PlanningRequest",
    "ResolvedOrigin",
    "PLANNING_CENTERS",
    "RankingPolicy",
    "RankingResult",
    "RouteEstimate",
    "TravelPreference",
    "Weather",
    "rank_areas",
    "GeoPoint",
    "GeocodingProvider",
    "POI",
    "AreaPOIProvider",
    "POIProvider",
    "ProviderResponse",
    "ProviderStatus",
    "TransitMatrix",
    "TransitMatrixProvider",
    "WeatherProvider",
    "AmapConfig",
    "AmapDriving",
    "AmapGeocoder",
    "AmapPOI",
    "AmapTransit",
    "AmapUsageMeter",
    "AmapWeather",
    "ShanghaiTaxiFarePolicy",
    "MetroL1Cache",
    "MetroGraph",
    "MetroRoute",
    "AreaAnchor",
    "MetroShortlistItem",
    "shortlist_areas",
    "MixedModeRouter",
    "MixedAreaAnchor",
    "rank_mixed_with_l1",
    "rank_with_l1",
    "QQContext",
    "QQMessage",
    "QQAdapter",
    "ConversationContext",
    "ConversationMessage",
    "QQShadowRuntime",
    "ShadowResult",
    "AreaApprovalRequired",
    "AreaRestaurantGroup",
    "RestaurantRecommendation",
    "RestaurantRequest",
    "RestaurantResult",
    "SelectedAreasRestaurantRequest",
    "SelectedAreasRestaurantResult",
    "select_restaurants",
    "select_restaurants_for_areas",
    "PlanningCoordinator",
    "PlanningStateError",
    "RankedAreaSelection",
    "RankingState",
    "RestaurantDraftState",
]
