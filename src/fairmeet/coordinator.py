"""Stateful authorization boundary for the two-turn planning workflow.

The model may interpret natural chat as a ranked-area selection, but only this
coordinator can bind that selection to a delivered ranking and authorize POI
lookups.  Provider calls remain deterministic and occur after all state checks.
"""

from __future__ import annotations

from .catalog import area_display_name
from .weather import provider_display_name

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Callable, Mapping, Sequence

from .cache.l1_metro import MetroL1Cache
from .models import PlanningRequest
from .planner import MixedAreaAnchor, rank_mixed_with_l1, rank_with_l1
from .providers import AreaPOIProvider, GeoPoint
from .ranker import RankedArea
from .restaurant import (
    SelectedAreasRestaurantRequest,
    SelectedAreasRestaurantResult,
    select_restaurants_for_areas,
)
from .routing.metro_graph import MetroGraph
from .routing.mixed import MixedModeRouter


class PlanningStateError(ValueError):
    """A stable, user-safe rejection of an invalid two-turn state transition."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RankedAreaSelection:
    """Typed semantic result for a user's explicit ranked-area approval."""

    planning_context_id: str
    ranking_id: str
    ranking_version: int
    ordinal: int
    source_message_id: str
    explicit_approval: bool

    def __post_init__(self) -> None:
        if not self.planning_context_id.strip() or not self.ranking_id.strip():
            raise ValueError("planning context and ranking IDs are required")
        if self.ranking_version < 1 or self.ordinal < 1:
            raise ValueError("ranking version and ordinal must be positive")
        if not self.source_message_id.strip():
            raise ValueError("selection source message ID is required")


@dataclass(frozen=True, slots=True)
class RankingState:
    group_id: str
    planning_context_id: str
    ranking_id: str
    ranking_version: int
    constraint_fingerprint: str
    ranked: tuple[RankedArea, ...]
    generated_at: datetime
    expires_at: datetime | None
    acknowledged_message_id: str | None = None
    acknowledged_at: datetime | None = None
    request: PlanningRequest | None = None

    @property
    def generated(self) -> bool:
        return True

    @property
    def acknowledged(self) -> bool:
        return self.acknowledged_at is not None


@dataclass(frozen=True, slots=True)
class RestaurantDraftState:
    group_id: str
    planning_context_id: str
    ranking_id: str
    ranking_version: int
    selected_area: str
    selection_message_id: str
    draft_id: str
    draft_text: str
    restaurants: SelectedAreasRestaurantResult
    generated_at: datetime
    acknowledged_message_id: str | None = None
    acknowledged_at: datetime | None = None

    @property
    def generated(self) -> bool:
        return True

    @property
    def acknowledged(self) -> bool:
        return self.acknowledged_at is not None


class PlanningCoordinator:
    """Own ranking references, approval checks, and restaurant draft state."""

    def __init__(
        self,
        cache: MetroL1Cache,
        router: MixedModeRouter | None,
        poi_provider: AreaPOIProvider,
        areas: Sequence[MixedAreaAnchor],
        *,
        top_k: int = 5,
        ranking_ttl: timedelta = timedelta(hours=6),
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        if not 1 <= top_k <= 5:
            raise ValueError("top_k must be between 1 and 5")
        if ranking_ttl <= timedelta(0):
            raise ValueError("ranking_ttl must be positive")
        area_names = [item.profile.name.casefold() for item in areas]
        if not area_names or len(area_names) != len(set(area_names)):
            raise ValueError("areas must be non-empty and unique")
        self.cache = cache
        self.graph = MetroGraph.from_cache(cache)
        self.router = router
        self.poi_provider = poi_provider
        self.areas = tuple(areas)
        self.top_k = top_k
        self.ranking_ttl = ranking_ttl
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self._rankings: dict[str, RankingState] = {}
        self._drafts: dict[str, RestaurantDraftState] = {}
        self._group_versions: dict[str, int] = {}

    def generate_l1_ranking(
        self, *, group_id: str, planning_context_id: str,
        request: PlanningRequest, participant_stations: Mapping[str, str],
    ) -> RankingState:
        """Use the same delivery/approval boundary for the offline metro path."""
        if any(p.travel.primary_mode != "metro" or p.travel.fallback_mode for p in request.participants):
            raise PlanningStateError("needs_live_routing", "Taxi requires live routing")
        ranking = rank_with_l1(
            request, self.graph, self.cache, participant_stations,
            tuple(a.profile for a in self.areas), top_k=self.top_k,
        )
        return self._save_ranking(group_id, planning_context_id, request, ranking.ranked, ttl=None)

    def _save_ranking(self, group_id, planning_context_id, request, ranked, *, ttl):
        self._require_text(group_id, "group_id")
        self._require_text(planning_context_id, "planning_context_id")
        now = self._now()
        version = self._group_versions.get(group_id, 0) + 1
        state = RankingState(
            group_id, planning_context_id, self.id_factory(), version,
            _constraint_fingerprint(request, self.cache, live=ttl is not None), tuple(ranked), now,
            now + ttl if ttl is not None else None, request=request,
        )
        self._rankings[state.ranking_id] = state
        self._group_versions[group_id] = version
        return state

    def ranking(self, group_id: str, ranking_id: str) -> RankingState:
        return self._ranking_for_group(group_id, ranking_id)

    def discard_ranking(self, group_id: str, ranking_id: str) -> None:
        self._ranking_for_group(group_id, ranking_id)
        del self._rankings[ranking_id]
        self._drafts = {k: v for k, v in self._drafts.items() if v.ranking_id != ranking_id}

    def discard_draft(self, draft_id: str) -> None:
        self._drafts.pop(draft_id, None)

    def forget_context(self, group_id: str, planning_context_id: str) -> None:
        """Release expired/ended session state without keeping chat history."""
        self._rankings = {k: v for k, v in self._rankings.items()
                          if (v.group_id, v.planning_context_id) != (group_id, planning_context_id)}
        self._drafts = {k: v for k, v in self._drafts.items()
                        if (v.group_id, v.planning_context_id) != (group_id, planning_context_id)}

    def generate_ranking(
        self,
        *,
        group_id: str,
        planning_context_id: str,
        request: PlanningRequest,
        participant_stations: Mapping[str, str],
        participant_points: Mapping[str, GeoPoint],
    ) -> RankingState:
        """Execute mixed routing and retain a generated, not-yet-delivered Top-K."""

        self._require_text(group_id, "group_id")
        self._require_text(planning_context_id, "planning_context_id")
        if self.router is None:
            raise PlanningStateError("needs_live_routing", "live router is not configured")
        ranking = rank_mixed_with_l1(
            request,
            self.graph,
            self.cache,
            participant_stations,
            participant_points,
            self.areas,
            self.router,
            top_k=self.top_k,
        )
        return self._save_ranking(group_id, planning_context_id, request, ranking.ranked, ttl=self.ranking_ttl)

    def acknowledge_ranking(
        self,
        *,
        group_id: str,
        ranking_id: str,
        ranking_version: int,
        delivered_message_id: str,
        delivered_at: datetime | None = None,
    ) -> RankingState:
        state = self._ranking_for_group(group_id, ranking_id)
        self._require_version(state, ranking_version)
        self._require_text(delivered_message_id, "delivered_message_id")
        acknowledged_at = delivered_at or self._now()
        self._require_aware(acknowledged_at, "delivered_at")
        updated = replace(
            state,
            acknowledged_message_id=delivered_message_id,
            acknowledged_at=acknowledged_at,
        )
        self._rankings[ranking_id] = updated
        return updated

    def approve_area_and_generate_restaurants(
        self,
        *,
        group_id: str,
        request: PlanningRequest,
        selection: RankedAreaSelection,
        restaurant_limit: int = 3,
        restaurant_query: str = "餐厅",
        now: datetime | None = None,
    ) -> RestaurantDraftState:
        """Validate a typed approval, then and only then call the POI provider."""

        state = self._ranking_for_group(group_id, selection.ranking_id)
        current_time = now or self._now()
        self._require_aware(current_time, "now")
        self._require_version(state, selection.ranking_version)
        if state.planning_context_id != selection.planning_context_id:
            raise PlanningStateError("context_mismatch", "selection belongs to another planning context")
        if not state.acknowledged:
            raise PlanningStateError("ranking_not_acknowledged", "ranking was generated but not acknowledged")
        if state.expires_at is not None and current_time >= state.expires_at:
            raise PlanningStateError("ranking_stale", "ranking has expired")
        if not selection.explicit_approval:
            raise PlanningStateError("approval_required", "explicit area approval is required")
        if _constraint_fingerprint(request, self.cache, live=state.expires_at is not None) != state.constraint_fingerprint:
            raise PlanningStateError("constraints_changed", "travel constraints changed after ranking")
        if selection.ordinal > len(state.ranked):
            raise PlanningStateError("unknown_rank", "selected rank is not present in the delivered ranking")
        if request.budget_per_person is None:
            raise PlanningStateError("budget_required", "restaurant filtering requires a budget")
        if restaurant_limit <= 0:
            raise ValueError("restaurant_limit must be positive")

        selected_area = state.ranked[selection.ordinal - 1].area
        anchors = {
            item.profile.name: item.point
            for item in self.areas
            if item.profile.name.casefold() == selected_area.casefold()
        }
        restaurants = select_restaurants_for_areas(
            self.poi_provider,
            anchors,
            SelectedAreasRestaurantRequest(
                (selected_area,),
                True,
                request.budget_per_person,
                len(request.participants),
                request.preferred_cuisines,
                request.excluded_cuisines,
                limit_per_area=restaurant_limit,
                query=restaurant_query,
            ),
        )
        draft = RestaurantDraftState(
            group_id=group_id,
            planning_context_id=state.planning_context_id,
            ranking_id=state.ranking_id,
            ranking_version=state.ranking_version,
            selected_area=selected_area,
            selection_message_id=selection.source_message_id,
            draft_id=self.id_factory(),
            draft_text=_restaurant_draft_text(selected_area, restaurants),
            restaurants=restaurants,
            generated_at=current_time,
        )
        self._drafts[draft.draft_id] = draft
        return draft

    def acknowledge_restaurant_draft(
        self,
        *,
        group_id: str,
        draft_id: str,
        delivered_message_id: str,
        delivered_at: datetime | None = None,
    ) -> RestaurantDraftState:
        try:
            state = self._drafts[draft_id]
        except KeyError as exc:
            raise PlanningStateError("unknown_draft", "restaurant draft does not exist") from exc
        if state.group_id != group_id:
            raise PlanningStateError("cross_group", "restaurant draft belongs to another group")
        self._require_text(delivered_message_id, "delivered_message_id")
        acknowledged_at = delivered_at or self._now()
        self._require_aware(acknowledged_at, "delivered_at")
        updated = replace(
            state,
            acknowledged_message_id=delivered_message_id,
            acknowledged_at=acknowledged_at,
        )
        self._drafts[draft_id] = updated
        return updated

    def _ranking_for_group(self, group_id: str, ranking_id: str) -> RankingState:
        try:
            state = self._rankings[ranking_id]
        except KeyError as exc:
            raise PlanningStateError("unknown_ranking", "ranking does not exist") from exc
        if state.group_id != group_id:
            raise PlanningStateError("cross_group", "ranking belongs to another group")
        return state

    @staticmethod
    def _require_version(state: RankingState, version: int) -> None:
        if state.ranking_version != version:
            raise PlanningStateError("ranking_version_mismatch", "ranking version does not match")

    def _now(self) -> datetime:
        value = self.clock()
        self._require_aware(value, "clock result")
        return value

    @staticmethod
    def _require_aware(value: datetime, field: str) -> None:
        if value.tzinfo is None:
            raise ValueError(f"{field} must be timezone-aware")

    @staticmethod
    def _require_text(value: str, field: str) -> None:
        if not value.strip():
            raise ValueError(f"{field} is required")


def _constraint_fingerprint(request: PlanningRequest, cache: MetroL1Cache, *, live: bool) -> str:
    def origin_key(participant):
        if participant.travel.primary_mode == "metro" and participant.resolved_origin is None:
            try:
                return {"station_id": cache.resolve_station(participant.origin).station_id}
            except KeyError:
                pass
        return {"text": participant.origin}

    # Restaurant filters apply to the explicitly chosen area, not ranking validity.
    payload = {
        "participants": [
            {
                "name": item.name,
                "origin": origin_key(item),
                "max_travel_minutes": item.max_travel_minutes,
                "travel": asdict(item.travel),
                "resolved_origin": asdict(item.resolved_origin) if item.resolved_origin else None,
            }
            for item in sorted(request.participants, key=lambda p: p.name)
        ],
        "weather": asdict(request.weather) if request.weather else None,
        "max_outdoor_walk_meters": request.max_outdoor_walk_meters,
    }
    # Static L1 travel times do not depend on the date or the wording of a time hint.
    if live:
        payload.update(meeting_at=request.meeting_at.isoformat() if request.meeting_at else None,
                       target_date=request.target_date.isoformat() if request.target_date else None,
                       time_hint=request.time_hint)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _restaurant_draft_text(
    selected_area: str,
    result: SelectedAreasRestaurantResult,
) -> str:
    group = result.areas[0]
    selected_area = area_display_name(selected_area)
    partial = group.provider_error == "partial_poi"
    if not group.recommendations:
        if partial:
            return f"已确认 {selected_area}。部分店铺信息不完整，剩余结果里暂时没有符合要求的候选喵。"
        if group.provider_status == "success":
            return f"已确认 {selected_area}。这次查到的店里，没有符合当前预算和菜系要求的候选喵。"
        return (
            f"已确认 {selected_area}。餐厅数据暂不可用，"
            "没有补写未经验证的店铺。"
        )
    lines = [f"已确认 {selected_area} 商圈，候选餐厅："]
    for index, recommendation in enumerate(group.recommendations, start=1):
        caveat = "；".join(recommendation.caveats)
        suffix = f"（{caveat}）" if caveat else ""
        lines.append(f"{index}. {recommendation.poi.name}{suffix}")
    if partial:
        lines.append("部分店铺信息不完整，已略过。")
    lines.append(f"来源：{provider_display_name(group.source)}，抓取时间：{group.fetched_at.isoformat()}")
    return "\n".join(lines)
