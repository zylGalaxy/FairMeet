"""QQ shadow runtime: receive context, plan, and produce an unsent draft."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from .cache.l1_metro import MetroL1Cache
from .constraints import constraints_from_decision, planning_request
from .conversation import ConversationContext
from .decision import AgentAction, AgentDecision, DecisionBackend
from .extraction import ConstraintExtractor, ExtractedConstraints
from .io import result_to_dict
from .models import AreaProfile, Weather
from .planner import rank_with_l1
from .providers import AreaPOIProvider, GeoPoint
from .qq import QQContext
from .restaurant import (
    AreaApprovalRequired,
    SelectedAreasRestaurantRequest,
    SelectedAreasRestaurantResult,
    select_restaurants_for_areas,
)
from .routing.metro_graph import MetroGraph
from .weather import SHANGHAI_TIMEZONE, WeatherOutlook


@dataclass(frozen=True, slots=True)
class ShadowResult:
    status: str
    run_id: str
    draft_reply: str | None
    sent: bool
    ranking: dict[str, Any] | None = None
    missing_fields: tuple[str, ...] = ()
    participant_needs: tuple[dict[str, Any], ...] = ()
    restaurant_groups: tuple[dict[str, Any], ...] = ()
    clarification_reply: str | None = None


class QQShadowRuntime:
    def __init__(
        self,
        cache: MetroL1Cache,
        extractor: ConstraintExtractor,
        areas: Sequence[AreaProfile],
        *,
        top_k: int = 5,
        decision_backend: DecisionBackend | None = None,
    ) -> None:
        self.cache = cache
        self.graph = MetroGraph.from_cache(cache)
        self.extractor = extractor
        self.areas = tuple(areas)
        self.top_k = top_k
        self.decision_backend = decision_backend

    def process(
        self,
        context: QQContext | ConversationContext,
        weather: Weather | WeatherOutlook | None | Callable[[], Weather | WeatherOutlook | None],
        *,
        run_id: str | None = None,
        decision: AgentDecision | None = None,
    ) -> tuple[ShadowResult, ExtractedConstraints | None]:
        current_run_id = run_id or self._new_run_id()
        if isinstance(context, QQContext):
            triggered = context.triggered
            visible_context = context.to_conversation_context()
        else:
            triggered = context.trigger_message_id is not None
            visible_context = context
        if not triggered:
            return ShadowResult("ignored", current_run_id, None, False), None

        # QQ and benchmark inputs keep separate wire schemas but share the
        # exact model-visible contract after their boundary adapters.
        if decision is None and self.decision_backend is None:
            constraints = self.extractor.extract(visible_context)
        else:
            if decision is None:
                assert self.decision_backend is not None
                decision = self.decision_backend.predict(visible_context)
            if decision.action == AgentAction.IGNORE:
                return ShadowResult("ignored", current_run_id, None, False), None
            if decision.action == AgentAction.READ_MORE:
                raise ValueError("READ_MORE must be resolved by the live planning application")
            if decision.action == AgentAction.RESPOND:
                return ShadowResult(
                    "memory_updated" if decision.memory_operations else "responded",
                    current_run_id,
                    decision.response_text,
                    False,
                ), None
            constraints = constraints_from_decision(decision)
        if constraints.missing_fields:
            draft = (
                decision.response_text
                if decision is not None and decision.response_text
                else "还需要补充：" + "、".join(constraints.missing_fields) + "。"
            )
            return ShadowResult(
                "needs_clarification",
                current_run_id,
                draft,
                False,
                missing_fields=constraints.missing_fields,
                participant_needs=self._participant_need_data(constraints),
            ), constraints

        taxi_participants = tuple(
            item.name
            for item in constraints.participants
            if item.primary_mode == "taxi" or item.fallback_mode == "taxi"
        )
        if taxi_participants:
            names = "、".join(self._participant_label(name) for name in taxi_participants)
            draft = "\n".join(self._participant_need_lines(constraints)) + "\n\n" + (
                f"已记录 {names} 明确选择打车或有条件回退打车；他们仍计入公平性计算。"
                "当前离线 L1 shadow 不能用地铁路线替代驾车路线，"
                "需要解析真实坐标并调用 Driving 后再给商圈草案。"
            )
            return ShadowResult(
                "needs_live_routing",
                current_run_id,
                draft,
                False,
                participant_needs=self._participant_need_data(constraints),
            ), constraints

        stations: dict[str, str] = {}
        for participant in constraints.participants:
            try:
                stations[participant.name] = self.cache.resolve_station(participant.station).name
            except KeyError:
                clarification = f"{self._participant_label(participant.name)}在{participant.station}哪一站附近？补充一个附近地铁站就能先比较商圈。"
                return ShadowResult(
                    "needs_clarification", current_run_id,
                    clarification,
                    False, missing_fields=("participants.*.origin",),
                    clarification_reply=clarification,
                ), constraints
        try:
            weather_data = weather() if callable(weather) else weather
        except Exception:
            # Forecast failures are advisory and must not block a shortlist.
            weather_data = None
        target_date = (
            constraints.meeting_at.astimezone(SHANGHAI_TIMEZONE).date()
            if constraints.meeting_at is not None else constraints.target_date
        )
        outlook = weather_data if isinstance(weather_data, WeatherOutlook) else None
        resolved_weather = (
            outlook.for_date(target_date, constraints.meeting_at)
            if outlook is not None
            else weather_data if target_date is not None else None
        )
        request = planning_request(constraints, resolved_weather)
        ranking = rank_with_l1(request, self.graph, self.cache, stations, self.areas, top_k=self.top_k)
        ranking_data = result_to_dict(ranking)
        draft = self._draft_reply(ranking_data, resolved_weather, constraints)
        if outlook is not None:
            draft += "\n\n" + outlook.summary(target_date)
        elif weather_data is None:
            draft += "\n\n近期天气预报暂不可用，先比较商圈，雨天日期待查询恢复后确认。"
        else:
            draft += "\n\n当前天气数据不包含多日预报，暂不能判断近期哪些日期有雨。"
        status = "draft_ready" if ranking_data["ranked"] else "no_candidate"
        return ShadowResult(
            status,
            current_run_id,
            draft,
            False,
            ranking_data,
            participant_needs=self._participant_need_data(constraints),
        ), constraints

    def process_area_selection(
        self,
        previous: ShadowResult,
        approved_areas: Sequence[str],
        provider: AreaPOIProvider,
        constraints: ExtractedConstraints,
        *,
        limit_per_area: int = 3,
        query: str = "餐厅",
    ) -> ShadowResult:
        """Run restaurant search after an explicit selection from prior Top-K."""

        if previous.ranking is None:
            raise AreaApprovalRequired("a ranked area draft is required before restaurant search")
        ranked_names = {
            str(item["area"]).casefold(): str(item["area"])
            for item in previous.ranking.get("ranked", ())
        }
        selected = tuple(area.strip() for area in approved_areas if area.strip())
        if not selected:
            raise AreaApprovalRequired("at least one area must be explicitly selected")
        unknown = [area for area in selected if area.casefold() not in ranked_names]
        if unknown:
            raise AreaApprovalRequired(
                "selected area is not in the previous ranking: " + "、".join(unknown)
            )
        canonical = tuple(ranked_names[area.casefold()] for area in selected)
        if constraints.budget_per_person is None:
            raise ValueError("restaurant stage requires a known per-person budget")
        profiles = {area.name.casefold(): area for area in self.areas}
        missing_profiles = [area for area in canonical if area.casefold() not in profiles]
        if missing_profiles:
            raise ValueError("missing selected area profiles: " + "、".join(missing_profiles))
        area_anchors: dict[str, GeoPoint] = {}
        for area in canonical:
            station = self.cache.resolve_station(profiles[area.casefold()].nearest_station)
            area_anchors[area] = GeoPoint(station.lat, station.lon)

        restaurants = select_restaurants_for_areas(
            provider,
            area_anchors,
            SelectedAreasRestaurantRequest(
                approved_areas=canonical,
                areas_approved=True,
                budget_per_person=constraints.budget_per_person,
                group_size=len(constraints.participants),
                preferred_cuisines=constraints.preferred_cuisines,
                excluded_cuisines=constraints.excluded_cuisines,
                limit_per_area=limit_per_area,
                query=query,
            ),
        )
        groups = tuple(self._restaurant_group_data(group) for group in restaurants.areas)
        has_recommendation = any(group.recommendations for group in restaurants.areas)
        return ShadowResult(
            status="restaurant_draft_ready" if has_recommendation else "no_restaurant_candidate",
            run_id=previous.run_id,
            draft_reply=self._restaurant_draft(restaurants),
            sent=False,
            ranking=previous.ranking,
            participant_needs=previous.participant_needs,
            restaurant_groups=groups,
        )

    @staticmethod
    def _new_run_id() -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]

    @staticmethod
    def _draft_reply(
        ranking: dict[str, Any],
        weather: Weather | None,
        constraints: ExtractedConstraints,
    ) -> str:
        ranked = ranking["ranked"][:3]
        if not ranked:
            lines = QQShadowRuntime._participant_need_lines(constraints)
            lines.extend(("", "推荐商圈：当前没有可行项，建议放宽一项约束后重试。"))
            return "\n".join(lines)
        lines = QQShadowRuntime._participant_need_lines(constraints)
        lines.extend(("", "推荐商圈："))
        if constraints.meeting_at is None:
            detail = "，".join(item for item in (
                constraints.target_date.isoformat() if constraints.target_date else None,
                constraints.time_hint,
            ) if item)
            lines.append(f"时间暂未定到几点{f'（{detail}）' if detail else ''}，先按出发地比较；交通时间为估算。")
        if constraints.budget_per_person is None:
            lines.append("预算暂未定，本轮不做价格筛选；选好区域后查具体餐厅时再确认。")
        if weather is not None:
            lines.append(f"所选日期天气参考：{weather.condition}、{weather.temperature_c:g}°C。")
        for index, item in enumerate(ranked, 1):
            route_summary = "；".join(
                QQShadowRuntime._route_summary(route)
                for route in item["participant_routes"]
            )
            lines.append(f"{index}. {item['area']}：{route_summary}")
        lines.append("以上为 L1 本地粗排结果，未知距离须经实时路线校准；请投票或否决商圈。")
        return "\n".join(lines)

    @staticmethod
    def _participant_need_lines(constraints: ExtractedConstraints) -> list[str]:
        lines = ["用户交通需求："]
        for participant in constraints.participants:
            if participant.mode_policy == "conditional" and participant.fallback_mode:
                mode = (
                    f"{QQShadowRuntime._mode_label(participant.primary_mode)}，"
                    f"条件回退{QQShadowRuntime._mode_label(participant.fallback_mode)}"
                )
            else:
                mode = QQShadowRuntime._mode_label(participant.primary_mode)
            needs = [f"从{participant.station}出发"]
            if participant.max_travel_minutes is not None:
                needs.append(f"最长{participant.max_travel_minutes}分钟")
            if participant.primary_mode == "taxi" or participant.fallback_mode == "taxi":
                if participant.max_taxi_cost_yuan is not None:
                    needs.append(f"打车不超过{participant.max_taxi_cost_yuan:g}元")
                if participant.max_taxi_distance_km is not None:
                    needs.append(f"不超过{participant.max_taxi_distance_km:g}公里")
            lines.append(f"- {QQShadowRuntime._participant_label(participant.name)}｜{mode}｜{'，'.join(needs)}")
        return lines

    @staticmethod
    def _participant_need_data(
        constraints: ExtractedConstraints,
    ) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "participant_id": participant.name,
                "origin": participant.station,
                "travel": {
                    "primary_mode": participant.primary_mode,
                    "fallback_mode": participant.fallback_mode,
                    "mode_policy": participant.mode_policy,
                    "evidence_message_ids": list(participant.travel_evidence_message_ids),
                },
                "needs": {
                    "max_travel_minutes": participant.max_travel_minutes,
                    **(
                        {
                            "max_taxi_cost_yuan": participant.max_taxi_cost_yuan,
                            "max_taxi_distance_km": participant.max_taxi_distance_km,
                        }
                        if participant.primary_mode == "taxi"
                        or participant.fallback_mode == "taxi"
                        else {}
                    ),
                },
            }
            for participant in constraints.participants
        )

    @staticmethod
    def _route_summary(route: dict[str, Any]) -> str:
        distance = route.get("distance_meters")
        if distance is None:
            distance_text = "距离待实时校准"
        elif distance >= 1000:
            distance_text = f"{distance / 1000:.1f}公里"
        else:
            distance_text = f"{distance:g}米"
        cost = route.get("estimated_cost_yuan")
        cost_text = f"/约{cost:g}元" if cost is not None else ""
        return (
            f"{QQShadowRuntime._participant_label(route['participant_id'])} {QQShadowRuntime._mode_label(route['mode'])}/"
            f"{distance_text}/{route['travel_minutes']}分钟{cost_text}"
        )

    @staticmethod
    def _mode_label(mode: str) -> str:
        return {"metro": "地铁", "taxi": "打车"}.get(mode, mode)

    @staticmethod
    def _participant_label(identity: str) -> str:
        if identity.startswith("guest:"):
            return "参与者" + chr(ord("A") + int(identity.rsplit(":", 1)[1]) - 1)
        return identity

    @staticmethod
    def _restaurant_draft(result: SelectedAreasRestaurantResult) -> str:
        lines = ["已选商圈餐厅推荐："]
        for group in result.areas:
            lines.append(f"\n{group.area}：")
            if group.provider_error == "partial_poi":
                lines.append("部分店铺信息不完整，已略过。")
            if not group.recommendations:
                reason = ("没有餐厅通过当前预算、菜系和已知硬约束"
                          if group.provider_status == "success" else "餐厅数据暂不可用")
                lines.append(f"- 暂无推荐：{reason}。来源 {group.source}，{group.fetched_at.isoformat()}")
                continue
            for index, recommendation in enumerate(group.recommendations, 1):
                poi = recommendation.poi
                cuisines = "、".join(poi.cuisines) or poi.type_name or "菜系待确认"
                price = f"人均{poi.price_per_person}元" if poi.price_per_person is not None else "人均待确认"
                rating = f"评分{poi.rating:g}" if poi.rating is not None else "评分待确认"
                distance = (
                    f"距商圈锚点{poi.distance_meters}米"
                    if poi.distance_meters is not None
                    else "距离待确认"
                )
                caveats = f"；{'、'.join(recommendation.caveats)}" if recommendation.caveats else ""
                lines.append(
                    f"{index}. {poi.name}｜{cuisines}｜{price}｜{rating}｜{distance}｜"
                    f"来源 {recommendation.source}@{recommendation.fetched_at.isoformat()}{caveats}"
                )
        lines.append("\n以上仅为未发送草稿；营业时间、容量或室内条件缺失时已明确标注待确认。")
        return "\n".join(lines)

    @staticmethod
    def _restaurant_group_data(group: Any) -> dict[str, Any]:
        payload = asdict(group)
        payload["fetched_at"] = group.fetched_at.isoformat()
        for index, recommendation in enumerate(group.recommendations):
            payload["recommendations"][index]["fetched_at"] = recommendation.fetched_at.isoformat()
        return payload


def write_run_record(
    runs_dir: str | Path,
    context: QQContext,
    constraints: ExtractedConstraints | None,
    result: ShadowResult,
    *,
    retention: str = "audit",
) -> Path:
    """Write a minimized audit record unless replayability is explicit.

    ``replayable`` retains chat text, participant constraints, rankings, and
    the draft reply.  It is intended only for synthetic fixtures or data whose
    retention has been separately approved.  The default ``audit`` mode keeps
    none of those payloads so a future live IM caller cannot persist raw chat
    merely by calling this helper with its defaults.
    """

    if retention not in {"audit", "replayable"}:
        raise ValueError("retention must be audit or replayable")
    run_dir = Path(runs_dir) / result.run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    audit = {
        "run_id": result.run_id,
        "status": result.status,
        "sent": result.sent,
        "message_count": len(context.messages),
        "has_constraints": constraints is not None,
        "has_ranking": result.ranking is not None,
        "restaurant_group_count": len(result.restaurant_groups),
        "missing_fields": list(result.missing_fields),
        "retention": retention,
    }
    (run_dir / "audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if retention == "audit":
        return run_dir

    messages = [
        {**asdict(message), "sent_at": message.sent_at.isoformat()}
        for message in context.messages
    ]
    (run_dir / "messages.json").write_text(json.dumps(messages, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if constraints is not None:
        payload = asdict(constraints)
        if constraints.meeting_at is not None:
            payload["meeting_at"] = constraints.meeting_at.isoformat()
        (run_dir / "parsed_constraints.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if result.ranking is not None:
        (run_dir / "ranking.json").write_text(json.dumps(result.ranking, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if result.restaurant_groups:
        (run_dir / "restaurants.json").write_text(
            json.dumps(result.restaurant_groups, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
    if result.draft_reply is not None:
        (run_dir / "final_response.txt").write_text(result.draft_reply + "\n", encoding="utf-8")
    return run_dir
