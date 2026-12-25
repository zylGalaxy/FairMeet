"""Constraint extraction contracts and a deterministic shadow-mode fixture."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Protocol

from .conversation import ConversationContext
from .qq import QQContext


CUISINES = {
    "中餐": "chinese",
    "本帮菜": "chinese",
    "火锅": "hotpot",
    "日料": "japanese",
    "日本菜": "japanese",
    "韩餐": "korean",
    "韩国菜": "korean",
    "西餐": "western",
    "东南亚菜": "southeast asian",
    "海鲜": "seafood",
}


@dataclass(frozen=True, slots=True)
class ExtractedParticipant:
    name: str
    station: str
    max_travel_minutes: int | None = None
    primary_mode: str = "metro"
    fallback_mode: str | None = None
    mode_policy: str = "default"
    max_taxi_cost_yuan: float | None = None
    max_taxi_distance_km: float | None = None
    travel_evidence_message_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExtractedConstraints:
    participants: tuple[ExtractedParticipant, ...]
    meeting_at: datetime | None
    budget_per_person: int | None
    preferred_cuisines: tuple[str, ...]
    excluded_cuisines: tuple[str, ...]
    max_outdoor_walk_meters: int | None
    missing_fields: tuple[str, ...]
    target_date: date | None = None
    time_hint: str | None = None


class ConstraintExtractor(Protocol):
    def extract(self, context: ConversationContext) -> ExtractedConstraints: ...


@dataclass(frozen=True, slots=True)
class ContextualTravelMode:
    """A participant's current mode state derived from the conversation.

    Evidence is retained so a correction can be audited instead of looking
    like a keyword-triggered flag. The production boundary expects an LLM (or
    another contextual resolver) to emit this shape; the fixture resolver
    below is deliberately conservative and deterministic for offline tests.
    """

    primary_mode: str = "metro"
    fallback_mode: str | None = None
    mode_policy: str = "default"
    evidence_message_ids: tuple[str, ...] = ()


class TravelModeContextResolver(Protocol):
    def resolve(
        self,
        context: ConversationContext | QQContext,
        participant_ids: Iterable[str],
    ) -> dict[str, ContextualTravelMode]: ...


class ContextualTravelModeFixtureResolver:
    """Resolve mode commitments from an active dining-planning context.

    This is not intended as production Chinese NLU. It models the semantics
    needed by deterministic fixtures: speaker ownership, an active meal
    planning window, commitment versus commentary/question/negation,
    conditional fallback, and chronological correction.
    """

    _dining_context_tokens = (
        "聚餐",
        "吃饭",
        "约饭",
        "晚饭",
        "午饭",
        "去哪吃",
        "餐厅",
        "预算",
        "人均",
        "@FairMeet",
    )
    _taxi_tokens = ("打车", "坐出租车", "叫网约车", "坐网约车")
    _metro_tokens = ("坐地铁", "乘地铁", "搭地铁", "地铁过去", "地铁前往")
    _self_tokens = ("我", "本人")
    _commitment_tokens = (
        "我会",
        "我要",
        "我准备",
        "我打算",
        "我决定",
        "我还是",
        "我改成",
        "我改为",
        "本人会",
        "本人准备",
        "本人打算",
        "直接",
    )
    _conditional_tokens = ("如果", "要是", "下雨就", "来不及就", "赶不上就")
    _question_tokens = ("吗", "么", "谁", "能不能", "要不要", "是否", "？", "?")
    _non_commitment_tokens = (
        "打车太贵",
        "不打车",
        "不会打车",
        "不想打车",
        "别打车",
        "不坐出租车",
        "不叫网约车",
        "讨论打车",
    )
    _metro_rejection_tokens = ("不坐地铁", "不乘地铁", "不搭地铁", "不会坐地铁")
    _third_party_tokens = ("我朋友", "我同事", "我对象", "让我", "让他", "让她")
    _other_trip_tokens = ("看电影", "上班", "去机场", "去医院", "回家", "接人", "出差")

    def resolve(
        self,
        context: ConversationContext | QQContext,
        participant_ids: Iterable[str],
    ) -> dict[str, ContextualTravelMode]:
        eligible = set(participant_ids)
        states = {participant_id: ContextualTravelMode() for participant_id in eligible}
        evidence: dict[str, list[str]] = {participant_id: [] for participant_id in eligible}
        dining_active = False

        for message in context.messages:
            sender = FixtureChatExtractor._sender_id(message)
            text = FixtureChatExtractor._content(message).replace(" ", "")
            message_id = str(getattr(message, "message_id", ""))

            # A location declaration is part of the current FairMeet request;
            # an unrelated earlier ride statement is not retroactively applied.
            if FixtureChatExtractor._location.search(text) or any(
                token in text for token in self._dining_context_tokens
            ):
                dining_active = True
            if not dining_active or sender not in eligible:
                continue

            update = self._interpret_owned_commitment(text)
            if update is None:
                continue
            evidence[sender].append(message_id)
            states[sender] = ContextualTravelMode(
                update.primary_mode,
                update.fallback_mode,
                update.mode_policy,
                tuple(evidence[sender]),
            )
        return states

    def _interpret_owned_commitment(self, text: str) -> ContextualTravelMode | None:
        has_taxi = any(token in text for token in self._taxi_tokens)
        has_metro = any(token in text for token in self._metro_tokens)
        if not (has_taxi or has_metro):
            return None
        if not any(token in text for token in self._self_tokens):
            return None
        if any(token in text for token in self._third_party_tokens):
            return None
        if any(token in text for token in self._other_trip_tokens):
            return None
        if any(token in text for token in self._question_tokens):
            return None

        conditional = any(token in text for token in self._conditional_tokens)
        committed = any(token in text for token in self._commitment_tokens)
        if conditional and has_taxi:
            return ContextualTravelMode("metro", "taxi", "conditional")

        # A negated taxi statement may still contain an affirmative correction
        # to metro, e.g. "我不打车，我还是坐地铁过去".
        taxi_rejected = any(token in text for token in self._non_commitment_tokens)
        metro_rejected = any(token in text for token in self._metro_rejection_tokens)
        if has_taxi and committed and not taxi_rejected:
            return ContextualTravelMode("taxi", None, "fixed")
        if has_metro and (committed or taxi_rejected) and not metro_rejected:
            return ContextualTravelMode("metro", None, "fixed")
        return None


class FixtureChatExtractor:
    """Parse a small, documented message dialect for local QQ simulations.

    Production extraction remains an LLM responsibility. This implementation
    exists so the complete shadow workflow can be exercised without a model or
    network access.
    """

    _location = re.compile(r"(?:我在|我从|从)\s*([^，,。；;\s]+?)(?:出发|附近|这边|$)")
    _budget = re.compile(r"(?:人均|预算)\s*(\d{2,4})")
    _travel = re.compile(r"(?:最多|最长|通勤不超过)\s*(\d{1,3})\s*分钟")
    _walk = re.compile(r"(?:步行|室外走路)(?:不超过|最多)?\s*(\d{2,4})\s*米")
    _meeting = re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?\s*(\d{1,2}):([0-5]\d)")

    def __init__(self, travel_mode_resolver: TravelModeContextResolver | None = None) -> None:
        self.travel_mode_resolver = travel_mode_resolver or ContextualTravelModeFixtureResolver()

    def extract(self, context: ConversationContext | QQContext) -> ExtractedConstraints:
        participants: dict[str, ExtractedParticipant] = {}
        budget: int | None = None
        meeting_at: datetime | None = None
        preferred: list[str] = []
        excluded: list[str] = []
        outdoor_limit = None

        for message in context.messages:
            # QQContext is retained for backwards compatibility.  New
            # adapters pass ConversationContext, whose field names are
            # intentionally platform-neutral.
            sender = self._sender_id(message)
            text = self._content(message)
            timestamp = self._timestamp(message)
            location = self._location.search(text)
            travel = self._travel.search(text)
            if location:
                station = location.group(1).strip()
                participants[sender] = ExtractedParticipant(
                    sender,
                    station,
                    int(travel.group(1)) if travel else None,
                )
            elif travel and sender in participants:
                current = participants[sender]
                participants[sender] = ExtractedParticipant(
                    current.name,
                    current.station,
                    int(travel.group(1)),
                    current.primary_mode,
                    current.fallback_mode,
                    current.mode_policy,
                    current.max_taxi_cost_yuan,
                    current.max_taxi_distance_km,
                    current.travel_evidence_message_ids,
                )

            budget_match = self._budget.search(text)
            if budget_match:
                budget = int(budget_match.group(1))
            walk_match = self._walk.search(text)
            if walk_match:
                outdoor_limit = int(walk_match.group(1))
            meeting_match = self._meeting.search(text)
            if meeting_match:
                year, month, day, hour, minute = map(int, meeting_match.groups())
                meeting_at = datetime(year, month, day, hour, minute, tzinfo=timestamp.tzinfo)

            for chinese, normalized in CUISINES.items():
                if chinese not in text:
                    continue
                before = text[max(0, text.index(chinese) - 4) : text.index(chinese)]
                target = excluded if any(token in before for token in ("不吃", "不要", "排除", "忌")) else preferred
                if normalized not in target:
                    target.append(normalized)

        travel_modes = self.travel_mode_resolver.resolve(context, participants)
        for sender, current in tuple(participants.items()):
            travel_mode = travel_modes.get(sender, ContextualTravelMode())
            participants[sender] = ExtractedParticipant(
                current.name,
                current.station,
                current.max_travel_minutes,
                travel_mode.primary_mode,
                travel_mode.fallback_mode,
                travel_mode.mode_policy,
                current.max_taxi_cost_yuan,
                current.max_taxi_distance_km,
                travel_mode.evidence_message_ids,
            )

        missing: list[str] = []
        if len(participants) < 2:
            missing.append("至少两位参与者的出发地")
        # Preserve the frozen deterministic benchmark's extraction contract.
        # The live decision path uses constraints_from_decision's flexible gate.
        if meeting_at is None:
            missing.append("聚餐日期和时间")
        if budget is None:
            missing.append("人均预算")
        return ExtractedConstraints(
            tuple(participants.values()),
            meeting_at,
            budget,
            tuple(preferred),
            tuple(excluded),
            outdoor_limit,
            tuple(missing),
        )

    @staticmethod
    def _sender_id(message: Any) -> str:
        return str(getattr(message, "sender_id", getattr(message, "sender", "")))

    @staticmethod
    def _content(message: Any) -> str:
        return str(getattr(message, "content", getattr(message, "text", "")))

    @staticmethod
    def _timestamp(message: Any) -> datetime:
        timestamp = getattr(message, "timestamp", None)
        if timestamp is None:
            timestamp = getattr(message, "sent_at")
        return timestamp
