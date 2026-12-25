"""Deterministic restaurant-stage gate and hard-constraint filtering."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from collections.abc import Mapping

from .providers import AreaPOIProvider, GeoPoint, POI, ProviderResponse


CUISINE_ALIASES = {
    "hotpot": ("hotpot", "火锅", "涮"),
    "japanese": ("japanese", "日本", "日料", "寿司", "居酒屋"),
    "barbecue": ("barbecue", "烧烤", "烤肉"),
    "sichuan": ("sichuan", "川菜", "四川"),
    "shanghainese": ("shanghainese", "本帮", "上海菜"),
    "vegetarian": ("vegetarian", "素食"),
}

NON_GROUP_DINING_TOKENS = (
    "甜品店",
    "糕饼店",
    "冷饮店",
    "冰淇淋",
    "咖啡厅",
    "茶艺馆",
    "酒吧",
)


class AreaApprovalRequired(ValueError):
    """Raised when restaurant search is attempted before area approval."""


@dataclass(frozen=True, slots=True)
class RestaurantRequest:
    approved_area: str
    area_approved: bool
    budget_per_person: int
    group_size: int
    preferred_cuisines: tuple[str, ...] = ()
    excluded_cuisines: tuple[str, ...] = ()
    require_indoor: bool = False
    require_capacity_confirmation: bool = False
    limit: int = 3

    def __post_init__(self) -> None:
        if not self.approved_area.strip():
            raise ValueError("approved_area is required")
        if self.budget_per_person <= 0 or self.group_size <= 0 or self.limit <= 0:
            raise ValueError("budget, group size, and limit must be positive")


@dataclass(frozen=True, slots=True)
class RestaurantRecommendation:
    poi: POI
    source: str
    fetched_at: datetime
    caveats: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RestaurantResult:
    recommendations: tuple[RestaurantRecommendation, ...]
    rejected: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class SelectedAreasRestaurantRequest:
    """Restaurant-stage request created only after explicit area selection."""

    approved_areas: tuple[str, ...]
    areas_approved: bool
    budget_per_person: int
    group_size: int
    preferred_cuisines: tuple[str, ...] = ()
    excluded_cuisines: tuple[str, ...] = ()
    require_indoor: bool = False
    require_capacity_confirmation: bool = False
    limit_per_area: int = 3
    query: str = "餐厅"
    radius_meters: int = 1500

    def __post_init__(self) -> None:
        normalized = [area.strip() for area in self.approved_areas]
        if not normalized or any(not area for area in normalized):
            raise ValueError("at least one approved area is required")
        if len({area.casefold() for area in normalized}) != len(normalized):
            raise ValueError("approved areas must be unique")
        if self.budget_per_person <= 0 or self.group_size <= 0 or self.limit_per_area <= 0:
            raise ValueError("budget, group size, and per-area limit must be positive")
        if not self.query.strip():
            raise ValueError("restaurant query is required")
        if not 1 <= self.radius_meters <= 50_000:
            raise ValueError("restaurant radius must be between 1 and 50000 meters")
        object.__setattr__(self, "approved_areas", tuple(normalized))


@dataclass(frozen=True, slots=True)
class AreaRestaurantGroup:
    area: str
    recommendations: tuple[RestaurantRecommendation, ...]
    rejected: tuple[tuple[str, str], ...]
    provider_status: str
    source: str
    fetched_at: datetime
    provider_error: str | None = None


@dataclass(frozen=True, slots=True)
class SelectedAreasRestaurantResult:
    areas: tuple[AreaRestaurantGroup, ...]


def select_restaurants(
    response: ProviderResponse[tuple[POI, ...]],
    request: RestaurantRequest,
) -> RestaurantResult:
    """Filter only POIs fetched inside an explicitly approved area.

    Unknown provider fields are retained as visible caveats; known violations
    are rejected. This avoids inventing price, opening-hours, indoor, or
    capacity facts that Amap did not supply.
    """

    if not request.area_approved:
        raise AreaApprovalRequired("restaurant search requires explicit area approval")
    if not response.usable:
        return RestaurantResult((), (("provider", response.error or response.status),))

    preferred = _cuisine_tokens(request.preferred_cuisines)
    excluded = _cuisine_tokens(request.excluded_cuisines)
    accepted: list[RestaurantRecommendation] = []
    rejected: list[tuple[str, str]] = []
    for poi in response.data:
        if poi.area.casefold() != request.approved_area.casefold():
            rejected.append((poi.name, "outside approved area"))
            continue
        cuisine_text = " ".join((poi.type_name or "", *poi.cuisines)).casefold()
        if any(token in cuisine_text and token not in preferred for token in NON_GROUP_DINING_TOKENS):
            rejected.append((poi.name, "not a group-dining restaurant"))
            continue
        if excluded and any(token in cuisine_text for token in excluded):
            rejected.append((poi.name, "excluded cuisine"))
            continue
        if poi.price_per_person is not None and poi.price_per_person > request.budget_per_person:
            rejected.append((poi.name, "known price exceeds budget"))
            continue
        if request.require_indoor and poi.indoor is not True:
            rejected.append((poi.name, "indoor access is not confirmed"))
            continue
        if poi.capacity is not None and poi.capacity < request.group_size:
            rejected.append((poi.name, "known capacity below group size"))
            continue
        if request.require_capacity_confirmation and poi.capacity is None:
            rejected.append((poi.name, "capacity is not confirmed"))
            continue

        caveats: list[str] = []
        if poi.price_per_person is None:
            caveats.append("人均价格待电话确认")
        if poi.opening_hours is None:
            caveats.append("营业时间待确认")
        if poi.capacity is None:
            caveats.append(f"{request.group_size}人接待能力待确认")
        if poi.indoor is None:
            caveats.append("室内连通性待确认")
        accepted.append(
            RestaurantRecommendation(
                poi=poi,
                source=response.source,
                fetched_at=response.fetched_at,
                caveats=tuple(caveats),
            )
        )

    def sort_key(item: RestaurantRecommendation) -> tuple[float, float, int, str]:
        poi = item.poi
        preferred_match = float(any(token in " ".join(poi.cuisines).casefold() for token in preferred))
        rating = poi.rating if poi.rating is not None else -1.0
        distance = poi.distance_meters if poi.distance_meters is not None else 1_000_000
        return (-preferred_match, -rating, distance, poi.name)

    accepted.sort(key=sort_key)
    return RestaurantResult(tuple(accepted[: request.limit]), tuple(rejected))


def select_restaurants_for_areas(
    provider: AreaPOIProvider,
    area_anchors: Mapping[str, GeoPoint],
    request: SelectedAreasRestaurantRequest,
) -> SelectedAreasRestaurantResult:
    """Search and filter restaurants for every explicitly selected area.

    Approval is checked before the first provider call. Results preserve the
    user's selection order and remain separated by area so a restaurant from
    one commercial area cannot be presented under another.
    """

    if not request.areas_approved:
        raise AreaApprovalRequired("restaurant search requires explicit area approval")
    anchors = {area.casefold(): point for area, point in area_anchors.items()}
    missing_anchors = [area for area in request.approved_areas if area.casefold() not in anchors]
    if missing_anchors:
        raise ValueError("missing area anchors: " + "、".join(missing_anchors))

    query = request.query
    if query == "餐厅":
        # Only explicit venue categories can override the normal dinner search.
        query = next((v for v in request.preferred_cuisines if v in NON_GROUP_DINING_TOKENS
                      and v not in request.excluded_cuisines), query)
    groups: list[AreaRestaurantGroup] = []
    for area in request.approved_areas:
        response = provider.search_around(
            area,
            anchors[area.casefold()],
            query,
            radius_meters=request.radius_meters,
        )
        result = select_restaurants(
            response,
            RestaurantRequest(
                approved_area=area,
                area_approved=True,
                budget_per_person=request.budget_per_person,
                group_size=request.group_size,
                preferred_cuisines=request.preferred_cuisines,
                excluded_cuisines=request.excluded_cuisines,
                require_indoor=request.require_indoor,
                require_capacity_confirmation=request.require_capacity_confirmation,
                limit=request.limit_per_area,
            ),
        )
        groups.append(
            AreaRestaurantGroup(
                area=area,
                recommendations=result.recommendations,
                rejected=result.rejected,
                provider_status=response.status,
                source=response.source,
                fetched_at=response.fetched_at,
                provider_error=response.error,
            )
        )
    return SelectedAreasRestaurantResult(tuple(groups))


def _cuisine_tokens(values: tuple[str, ...]) -> tuple[str, ...]:
    tokens: list[str] = []
    for value in values:
        normalized = value.casefold()
        tokens.extend(CUISINE_ALIASES.get(normalized, (normalized,)))
    return tuple(dict.fromkeys(tokens))
