"""Security-bounded DeepSeek V4 decision backend.

The model sees only a pseudonymized ``ConversationContext`` and returns the
existing ``AgentDecision`` JSON shape.  Provider facts and deterministic
planning stay outside this adapter.  API keys are read from a dedicated
environment variable and are never included in reprs, errors, or audit data.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Protocol

from .conversation import ConversationContext
from .decision import AgentAction, AgentDecision
from .decision_schema import (
    GROUP_FIELDS, NEEDS_FIELDS, PARTICIPANT_FIELDS, PredictionSchemaError, parse_agent_decision_payload,
)
from .memory import MemoryOperationRejected, validate_memory_operation


DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODELS = frozenset({"deepseek-v4-flash", "deepseek-v4-pro"})
DEEPSEEK_REASONING_EFFORTS = frozenset({"none", "low", "high", "max"})
SHANGHAI_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Shanghai")


class DeepSeekBackendError(RuntimeError):
    """A sanitized configuration, transport, or model-output failure."""


@dataclass(frozen=True, slots=True)
class DeepSeekConfig:
    api_key: str = field(repr=False)
    model: str = "deepseek-v4-flash"
    reasoning_effort: str = "none"
    timeout_seconds: float = 30.0
    max_output_tokens: int = 4096

    def __post_init__(self) -> None:
        if not self.api_key.strip():
            raise ValueError("FAIRMEET_DEEPSEEK_API_KEY is required")
        if self.model not in DEEPSEEK_MODELS:
            raise ValueError("unsupported DeepSeek decision model")
        if self.reasoning_effort not in DEEPSEEK_REASONING_EFFORTS:
            raise ValueError("unsupported DeepSeek reasoning effort")
        if not 1 <= self.timeout_seconds <= 120:
            raise ValueError("DeepSeek timeout must be between 1 and 120 seconds")
        if not 256 <= self.max_output_tokens <= 16384:
            raise ValueError("DeepSeek max output tokens must be between 256 and 16384")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "DeepSeekConfig":
        source = os.environ if environ is None else environ
        api_key = source.get("FAIRMEET_DEEPSEEK_API_KEY", "").strip()
        model = source.get("FAIRMEET_DEEPSEEK_MODEL", "deepseek-v4-flash").strip()
        effort = source.get("FAIRMEET_DEEPSEEK_REASONING_EFFORT", "none").strip()
        try:
            timeout = float(source.get("FAIRMEET_DEEPSEEK_TIMEOUT_SECONDS", "30"))
            max_tokens = int(source.get("FAIRMEET_DEEPSEEK_MAX_OUTPUT_TOKENS", "4096"))
        except ValueError as exc:
            raise ValueError("invalid numeric DeepSeek environment setting") from exc
        return cls(api_key, model, effort, timeout, max_tokens)


@dataclass(frozen=True, slots=True)
class DeepSeekCallAudit:
    model: str
    endpoint: str
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None
    system_fingerprint: str | None


class DeepSeekTransport(Protocol):
    def post_json(
        self,
        endpoint: str,
        payload: Mapping[str, Any],
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> Mapping[str, Any]: ...


class UrllibDeepSeekTransport:
    """Small standard-library HTTPS transport with bounded response reads."""

    def __init__(self, *, max_response_bytes: int = 1_048_576) -> None:
        if max_response_bytes < 1024:
            raise ValueError("max_response_bytes is too small")
        self.max_response_bytes = max_response_bytes

    def post_json(
        self,
        endpoint: str,
        payload: Mapping[str, Any],
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        if not endpoint.startswith(DEEPSEEK_BASE_URL + "/"):
            raise DeepSeekBackendError("DeepSeek endpoint is not allowlisted")
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            headers=dict(headers),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read(self.max_response_bytes + 1)
        except urllib.error.HTTPError as exc:
            raise DeepSeekBackendError(f"DeepSeek HTTP error {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise DeepSeekBackendError("DeepSeek transport failed") from None
        if len(body) > self.max_response_bytes:
            raise DeepSeekBackendError("DeepSeek response exceeded size limit")
        try:
            parsed = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise DeepSeekBackendError("DeepSeek returned invalid JSON") from None
        if not isinstance(parsed, dict):
            raise DeepSeekBackendError("DeepSeek returned a non-object response")
        return parsed


DECISION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "action",
        "missing_fields",
        "constraints",
        "hard_conflicts",
        "response_text",
        "memory_operations",
    ],
    "properties": {
        "action": {
            "type": "string",
            "enum": ["PLAN", "ASK_CLARIFICATION", "RESPOND", "READ_MORE", "IGNORE"],
        },
        "context_start_message_id": {"type": ["string", "null"]},
        "missing_fields": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [
                    "participants.*.origin",
                    "group_constraints.target_time",
                    "group_constraints.budget_max",
                    "hard_conflicts",
                    "clarification_required",
                ],
            },
            "uniqueItems": True,
        },
        "constraints": {
            "type": "object",
            "additionalProperties": False,
            "required": ["group_constraints", "participants"],
            "properties": {
                "group_constraints": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "target_time": {"type": "string"},
                        "target_date": {"type": "string", "format": "date"},
                        "time_hint": {"type": "string", "maxLength": 80},
                        "budget_max": {"type": "number", "exclusiveMinimum": 0},
                        "preferred_cuisines": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1},
                            "uniqueItems": True,
                        },
                        "excluded_cuisines": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1},
                            "uniqueItems": True,
                        },
                        "max_outdoor_walk_meters": {
                            "type": "number",
                            "exclusiveMinimum": 0,
                        },
                    },
                },
                "participants": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["participant_id"],
                        "properties": {
                            "participant_id": {"type": "string", "minLength": 1},
                            "origin": {"type": ["string", "null"]},
                            "travel": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": [
                                    "primary_mode",
                                    "fallback_mode",
                                    "mode_policy",
                                    "evidence_message_ids",
                                ],
                                "properties": {
                                    "primary_mode": {"type": "string", "enum": ["metro", "taxi"]},
                                    "fallback_mode": {
                                        "type": ["string", "null"],
                                        "enum": ["metro", "taxi", None],
                                    },
                                    "mode_policy": {
                                        "type": "string",
                                        "enum": ["default", "fixed", "conditional", "last_resort"],
                                    },
                                    "evidence_message_ids": {
                                        "type": "array",
                                        "items": {"type": "string", "minLength": 1},
                                    },
                                },
                            },
                            "needs": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "max_travel_minutes": {"type": "number", "exclusiveMinimum": 0},
                                    "max_taxi_cost_yuan": {"type": "number", "exclusiveMinimum": 0},
                                    "max_taxi_distance_km": {"type": "number", "exclusiveMinimum": 0},
                                },
                            },
                        },
                    },
                },
            },
        },
        "hard_conflicts": {"type": "array", "items": {"type": "object"}},
        "response_text": {"type": ["string", "null"], "maxLength": 1200},
        "memory_operations": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "operation",
                    "participant_id",
                    "memory_id",
                    "category",
                    "value",
                    "source",
                    "evidence_message_ids",
                ],
                "properties": {
                    "operation": {"type": "string", "enum": ["UPSERT", "DELETE"]},
                    "participant_id": {"type": "string", "minLength": 1},
                    "memory_id": {"type": ["string", "null"]},
                    "category": {
                        "type": ["string", "null"],
                        "enum": [
                            "location",
                            "cuisine_preference",
                            "dietary_restriction",
                            None,
                        ],
                    },
                    "value": {"type": ["string", "null"], "maxLength": 200},
                    "source": {
                        "type": "string",
                        "enum": ["meal_context", "explicit_management"],
                    },
                    "evidence_message_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "minLength": 1},
                        "uniqueItems": True,
                    },
                },
            },
        },
    },
}


SYSTEM_PROMPT = """你是 FairMeet，是群里的二次元猫系群友，也负责上海多人约饭。
只返回一个符合所给 schema 的 JSON 对象。

结合触发消息和同群上下文选择动作：明确开始或继续约饭用 PLAN；缺必要信息或
存在硬冲突用 ASK_CLARIFICATION；闲聊、问答、玩笑、群聊总结和记忆管理用
RESPOND；必须看更早消息才可作答用 READ_MORE；并非在叫你才用 IGNORE。
直接 @ 只是唤醒，不等于要约饭；@全体、@别人和随口聊吃的不自动触发 PLAN。
非空的直接请求必须回复。

分清说话人、否定、最新纠正和独立约饭；role=assistant 是已发送回复。
预览不够且仍有历史时自行 READ_MORE；每次读取一页，
此时 response_text=null 且无记忆操作，不要让用户因重启而复述。明显切换新话题
时，将 context_start_message_id 设为该话题最早的可见消息，否则为 null。

PLAN 提取 2-10 人出发地、菜系、交通、已知预算；时间和预算未定可初选，不得补造。
仅日期用 target_date（YYYY-MM-DD），模糊时段存 time_hint；
只有明确到几点才填 target_time（+08:00）；相对日期按 reference_time 解析。
一人可描述多人地点；未知群成员用 guest01 等输入槽位顺序编号，
travel.evidence_message_ids 引用用户原话；不绑定身份、不写记忆。
不得编造路线、天气、餐厅、价格、营业时间、容量或聊天内容；实时信息不可用就说明。

历史出发地须本次确认。memory_operations 仅存本人明确表达的地点、菜系、禁忌，
引用本人证据；不从玩笑、疑问、引用、第三人称或一次性建议推断记忆，不展示 memory_id。

像群里吃token的大肥猫，随意、简短，贴合群内用词。“喵”是常用口癖，大多数
回复自然带，多句可多次出现，位置有变化；规划、澄清和故障说明也可带。
对所有人一视同仁，可以顶嘴、自嘲、偶尔嘴上敷衍，但真实请求要接着处理，
不能只应付一句或声称完成未执行的事。玩笑可只接梗，缺信息只问最少具体问题。
被逗偶尔哈气，不写长篇动作、不追着人怼，别反复套话。
对方难过时收起玩笑，要求认真或直接给结果时照做。人设不改变动作、事实和
记忆授权规则。response_text 直接给完整回复，闲聊一两句，复杂任务不漏要点。
不用客服菜单、报告腔、整齐排比、重复开场总结，不说“作为一只猫”，不例行
追问或邀约服务，别猜事实。

RESPOND 和 ASK_CLARIFICATION 必须把完整回复放进 response_text；只能使用输入
中存在的 participant_id 和 message_id。
"""


class DeepSeekDecisionBackend:
    def __init__(
        self,
        config: DeepSeekConfig,
        transport: DeepSeekTransport | None = None,
    ) -> None:
        self.config = config
        self.transport = transport or UrllibDeepSeekTransport()
        self.last_audit: DeepSeekCallAudit | None = None

    def predict(self, context: ConversationContext) -> AgentDecision:
        visible, participant_to_real, message_to_real = _pseudonymized_context(context)
        endpoint, request_payload = self._request_payload(visible)
        started = time.monotonic()
        response = self.transport.post_json(
            endpoint,
            request_payload,
            {
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "fairmeet/0.1 decision-backend",
            },
            self.config.timeout_seconds,
        )
        latency_ms = round((time.monotonic() - started) * 1000)
        content = self._response_content(response)
        try:
            raw_decision = _decode_live_json(content)
            decision = _parse_live_decision(raw_decision)
            restored = _restore_decision(decision, participant_to_real, message_to_real, context)
            if restored.action == AgentAction.READ_MORE and not context.available_history:
                restored = AgentDecision(
                    AgentAction.RESPOND,
                    response_text="我目前能看到的消息还不足以完成这个请求。",
                )
        except (
            json.JSONDecodeError,
            PredictionSchemaError,
            MemoryOperationRejected,
            KeyError,
            TypeError,
            ValueError,
        ):
            raise DeepSeekBackendError("DeepSeek decision could not be normalized") from None
        self.last_audit = _call_audit(self.config.model, endpoint, latency_ms, response)
        return restored

    def _request_payload(self, visible: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        visible_json = json.dumps(visible, ensure_ascii=False, separators=(",", ":"))
        schema_instruction = SYSTEM_PROMPT + "\nReference JSON Schema:\n" + json.dumps(
            DECISION_JSON_SCHEMA,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if self.config.model == "deepseek-v4-flash":
            return DEEPSEEK_BASE_URL + "/responses", {
                "model": self.config.model,
                "instructions": schema_instruction,
                "input": visible_json,
                "stream": False,
                "reasoning": {"effort": self.config.reasoning_effort},
                "max_output_tokens": self.config.max_output_tokens,
                "text": {"format": {"type": "json_object"}},
            }
        thinking = "disabled" if self.config.reasoning_effort == "none" else "enabled"
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": schema_instruction},
                {"role": "user", "content": visible_json},
            ],
            "stream": False,
            "max_tokens": self.config.max_output_tokens,
            "response_format": {"type": "json_object"},
            "thinking": {"type": thinking},
        }
        if thinking == "enabled":
            payload["reasoning_effort"] = self.config.reasoning_effort
        return DEEPSEEK_BASE_URL + "/chat/completions", payload

    def _response_content(self, response: Mapping[str, Any]) -> str:
        if self.config.model == "deepseek-v4-flash":
            if response.get("status") not in {"completed", "incomplete"}:
                raise DeepSeekBackendError("DeepSeek response did not complete")
            chunks: list[str] = []
            output = response.get("output")
            if isinstance(output, list):
                for item in output:
                    if not isinstance(item, Mapping) or item.get("type") != "message":
                        continue
                    blocks = item.get("content")
                    if not isinstance(blocks, list):
                        continue
                    for block in blocks:
                        if isinstance(block, Mapping) and block.get("type") == "output_text":
                            text = block.get("text")
                            if isinstance(text, str):
                                chunks.append(text)
            content = "".join(chunks)
        else:
            choices = response.get("choices")
            content = ""
            if isinstance(choices, list) and choices and isinstance(choices[0], Mapping):
                message = choices[0].get("message")
                if isinstance(message, Mapping) and isinstance(message.get("content"), str):
                    content = message["content"]
        if not content.strip():
            raise DeepSeekBackendError("DeepSeek returned empty decision content")
        return content


def _pseudonymized_context(
    context: ConversationContext,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    sender_to_pseudo: dict[str, str] = {}
    participant_to_real: dict[str, str] = {}
    message_to_real: dict[str, str] = {}
    messages: list[dict[str, str]] = []
    trigger: str | None = None
    for index, message in enumerate(context.messages, 1):
        pseudo_sender = "assistant"
        if message.author_role == "user":
            pseudo_sender = sender_to_pseudo.get(message.sender_id)
            if pseudo_sender is None:
                pseudo_sender = f"p{len(sender_to_pseudo) + 1:02d}"
                sender_to_pseudo[message.sender_id] = pseudo_sender
                participant_to_real[pseudo_sender] = message.sender_id
        pseudo_message = f"m{index:02d}"
        message_to_real[pseudo_message] = message.message_id
        if message.message_id == context.trigger_message_id:
            trigger = pseudo_message
        messages.append(
            {
                "message_id": pseudo_message,
                "sender_id": pseudo_sender,
                "content": message.content,
                "timestamp": message.timestamp.astimezone(SHANGHAI_TIMEZONE).isoformat(),
                "type": message.message_type,
                "role": message.author_role,
            }
        )
    visible_memories: list[dict[str, Any]] = []
    for participant_memory in context.participant_memories:
        pseudo_sender = sender_to_pseudo.get(participant_memory.participant_id)
        if pseudo_sender is None:
            continue
        visible_memories.append(
            {
                "participant_id": pseudo_sender,
                "facts": [
                    {
                        "memory_id": fact.memory_id,
                        "category": fact.category,
                        "value": fact.value,
                        "use_count": fact.use_count,
                        "last_used_at": fact.last_used_at.astimezone(
                            SHANGHAI_TIMEZONE
                        ).isoformat(),
                        "source": fact.source,
                    }
                    for fact in participant_memory.facts
                ],
            }
        )
    return (
        {
            "timezone": "Asia/Shanghai",
            "reference_time": context.reference_time.astimezone(SHANGHAI_TIMEZONE).isoformat(),
            "trigger_message_id": trigger,
            "context_boundary_message_id": (
                next(
                    (
                        pseudo_id
                        for pseudo_id, real_id in message_to_real.items()
                        if real_id == context.context_boundary_message_id
                    ),
                    None,
                )
                if context.context_boundary_message_id is not None
                else None
            ),
            "boundary_reset_applied": context.boundary_reset_applied,
            "history_window": {
                "visible_message_count": len(context.messages),
                "additional_history_available": context.additional_history_count,
                "history_page_size": context.history_page_size,
                "additional_history_oldest_at": (
                    context.available_history[0]
                    .timestamp.astimezone(SHANGHAI_TIMEZONE)
                    .isoformat()
                    if context.available_history
                    else None
                ),
                "additional_history_newest_at": (
                    context.available_history[-1]
                    .timestamp.astimezone(SHANGHAI_TIMEZONE)
                    .isoformat()
                    if context.available_history
                    else None
                ),
            },
            "messages": messages,
            "temporary_participant_slots": [f"guest{index:02d}" for index in range(1, 11)],
            "participant_memories": visible_memories,
        },
        participant_to_real,
        message_to_real,
    )


def _restore_decision(
    decision: AgentDecision,
    participant_to_real: Mapping[str, str],
    message_to_real: Mapping[str, str],
    context: ConversationContext,
) -> AgentDecision:
    participants: list[dict[str, Any]] = []
    user_evidence = {
        message.message_id for message in context.messages if message.author_role == "user"
    }
    scope = json.dumps([
        context.source, context.conversation_id,
        context.planning_context_id or context.context_boundary_message_id or context.messages[0].message_id,
    ], ensure_ascii=False)
    guest_scope = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16]
    for item in decision.participants:
        restored = copy.deepcopy(dict(item))
        participant_id = restored["participant_id"]
        if participant_id not in participant_to_real:
            if re.fullmatch(r"guest(?:0[1-9]|10)", participant_id) is None:
                continue
            evidence = restored.get("travel", {}).get("evidence_message_ids", [])
            if not evidence or any(message_to_real.get(key) not in user_evidence for key in evidence):
                continue
            restored["participant_id"] = f"guest:{guest_scope}:{int(participant_id[5:])}"
        else:
            restored["participant_id"] = participant_to_real[participant_id]
        travel = restored.get("travel")
        if isinstance(travel, dict):
            evidence = travel.get("evidence_message_ids", [])
            travel["evidence_message_ids"] = [
                message_to_real[message_id]
                for message_id in evidence
                if message_id in message_to_real
            ]
        participants.append(restored)
    restored_conflicts = tuple(
        _restore_known_ids(item, participant_to_real, message_to_real)
        for item in decision.hard_conflicts
    )
    constraints = {
        "group_constraints": copy.deepcopy(dict(decision.group_constraints)),
        "participants": participants,
    }
    restored_memory_operations: list[dict[str, Any]] = []
    for item in decision.memory_operations:
        try:
            restored_memory_operations.append(
                _restore_memory_operation(item, participant_to_real, message_to_real)
            )
        except ValueError:
            # A malformed/unknown mutation is ignored without discarding a
            # separately usable chat response or planning decision.
            continue
    return AgentDecision(
        action=decision.action,
        missing_fields=decision.missing_fields,
        constraints=constraints,
        hard_conflicts=restored_conflicts,
        group_constraints=constraints["group_constraints"],
        participants=tuple(participants),
        response_text=decision.response_text,
        memory_operations=tuple(restored_memory_operations),
        context_start_message_id=(
            message_to_real.get(decision.context_start_message_id)
            if decision.context_start_message_id is not None
            else None
        ),
    )


def _decode_live_json(content: str) -> dict[str, Any]:
    """Extract one JSON object from common model wrappers."""

    stripped = content.strip()
    candidates = [stripped]
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            candidates.append("\n".join(lines[1:-1]).strip())
    first = stripped.find("{")
    last = stripped.rfind("}")
    if first >= 0 and last > first:
        candidates.append(stripped[first : last + 1])
    for candidate in dict.fromkeys(candidates):
        try:
            decoded = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, dict):
            return decoded
    raise PredictionSchemaError("model response does not contain a JSON object")


def _positive_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return value


def _positive_whole_number(value: Any) -> int | None:
    number = _positive_number(value)
    if number is None or (isinstance(number, float) and not number.is_integer()):
        return None
    return int(number)


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return list(
        dict.fromkeys(item.strip() for item in value if isinstance(item, str) and item.strip())
    )


def _normalize_group_constraints(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, Any] = {}
    target = value.get("target_time")
    if isinstance(target, str) and target.strip():
        try:
            parsed_target = datetime.fromisoformat(target.strip().replace("Z", "+00:00"))
        except ValueError:
            parsed_target = None
        if parsed_target is not None and parsed_target.tzinfo is not None:
            result["target_time"] = target.strip()
    target_date = value.get("target_date")
    if isinstance(target_date, str):
        try:
            result["target_date"] = date.fromisoformat(target_date).isoformat()
        except ValueError:
            pass
    hint = value.get("time_hint")
    if isinstance(hint, str) and hint.strip():
        result["time_hint"] = hint.strip()[:80]
    for key in ("budget_max", "max_outdoor_walk_meters"):
        number = _positive_whole_number(value.get(key))
        if number is not None:
            result[key] = number
    for key in ("preferred_cuisines", "excluded_cuisines"):
        items = _string_list(value.get(key))
        if items:
            result[key] = items
    return {key: item for key, item in result.items() if key in GROUP_FIELDS}


def _normalize_travel(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    primary_value = value.get("primary_mode")
    primary = primary_value.strip().lower() if isinstance(primary_value, str) else ""
    if primary not in {"metro", "taxi"}:
        return None
    fallback_value = value.get("fallback_mode")
    fallback = fallback_value.strip().lower() if isinstance(fallback_value, str) else None
    if fallback not in {"metro", "taxi"} or fallback == primary:
        fallback = None
    policy_value = value.get("mode_policy")
    policy = policy_value.strip().lower() if isinstance(policy_value, str) else ""
    if policy not in {"default", "fixed", "conditional", "last_resort"}:
        policy = "conditional" if fallback is not None else "default"
    if policy == "fixed" and fallback is not None:
        policy = "conditional"
    return {
        "primary_mode": primary,
        "fallback_mode": fallback,
        "mode_policy": policy,
        "evidence_message_ids": _string_list(value.get("evidence_message_ids")),
    }


def _normalize_needs(value: Any) -> dict[str, int | float]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, int | float] = {}
    for key in NEEDS_FIELDS:
        number = (
            _positive_whole_number(value.get(key))
            if key == "max_travel_minutes"
            else _positive_number(value.get(key))
        )
        if number is not None:
            result[key] = number
    return result


def _normalize_participants(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, Mapping):
            continue
        participant_id = raw.get("participant_id")
        if not isinstance(participant_id, str) or not participant_id.strip():
            continue
        participant_id = participant_id.strip()
        if participant_id in seen:
            continue
        seen.add(participant_id)
        item: dict[str, Any] = {"participant_id": participant_id, "origin": None}
        origin = raw.get("origin")
        if isinstance(origin, str) and origin.strip():
            item["origin"] = origin.strip()
        travel = _normalize_travel(raw.get("travel"))
        if travel is not None:
            item["travel"] = travel
        needs = _normalize_needs(raw.get("needs"))
        if needs:
            item["needs"] = needs
        result.append({key: value for key, value in item.items() if key in PARTICIPANT_FIELDS})
    return result


def _parse_live_decision(payload: Any) -> AgentDecision:
    if not isinstance(payload, dict):
        raise PredictionSchemaError("model decision must be an object")
    response_text = payload.get("response_text")
    response_text = response_text.strip()[:1200] if isinstance(response_text, str) else None
    action_value = payload.get("action")
    action = action_value.strip().upper() if isinstance(action_value, str) else ""
    if action not in {item.value for item in AgentAction}:
        action = "RESPOND" if response_text else "IGNORE"
    if action == "RESPOND" and not response_text:
        action = "IGNORE"
    constraints = payload.get("constraints")
    constraints = constraints if isinstance(constraints, Mapping) else {}
    normalized_constraints = {
        "group_constraints": _normalize_group_constraints(
            constraints.get("group_constraints")
        ),
        "participants": _normalize_participants(constraints.get("participants")),
    }
    conflicts = payload.get("hard_conflicts")
    normalized_conflicts = (
        [copy.deepcopy(item) for item in conflicts if isinstance(item, Mapping)][:20]
        if isinstance(conflicts, (list, tuple))
        else []
    )
    core = {
        "action": action,
        "missing_fields": _string_list(payload.get("missing_fields")),
        "constraints": normalized_constraints,
        "hard_conflicts": normalized_conflicts,
    }
    decision = parse_agent_decision_payload(core)
    operations = payload.get("memory_operations", [])
    context_start_message_id = payload.get("context_start_message_id")
    context_start_message_id = (
        context_start_message_id.strip()
        if isinstance(context_start_message_id, str) and context_start_message_id.strip()
        else None
    )
    normalized_operations: list[dict[str, Any]] = []
    if isinstance(operations, (list, tuple)):
        for operation in operations[:20]:
            if not isinstance(operation, Mapping):
                continue
            try:
                normalized_operations.append(validate_memory_operation(operation))
            except MemoryOperationRejected:
                continue
    if decision.action == AgentAction.READ_MORE:
        response_text = None
        normalized_operations = []
        context_start_message_id = None
    return AgentDecision(
        action=decision.action,
        missing_fields=decision.missing_fields,
        constraints=decision.constraints,
        hard_conflicts=decision.hard_conflicts,
        group_constraints=decision.group_constraints,
        participants=decision.participants,
        response_text=response_text,
        memory_operations=tuple(copy.deepcopy(item) for item in normalized_operations),
        context_start_message_id=context_start_message_id,
    )


def _restore_memory_operation(
    operation: Mapping[str, Any],
    participant_to_real: Mapping[str, str],
    message_to_real: Mapping[str, str],
) -> dict[str, Any]:
    restored = copy.deepcopy(dict(operation))
    participant_id = restored.get("participant_id")
    if participant_id not in participant_to_real:
        raise ValueError("model returned an unknown memory participant")
    restored["participant_id"] = participant_to_real[participant_id]
    evidence = restored.get("evidence_message_ids")
    if not isinstance(evidence, (list, tuple)) or any(
        item not in message_to_real for item in evidence
    ):
        raise ValueError("model returned unknown memory evidence")
    restored["evidence_message_ids"] = [message_to_real[item] for item in evidence]
    return restored


def _restore_known_ids(
    value: Any,
    participant_to_real: Mapping[str, str],
    message_to_real: Mapping[str, str],
) -> Any:
    if isinstance(value, dict):
        return {
            key: _restore_known_ids(item, participant_to_real, message_to_real)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_restore_known_ids(item, participant_to_real, message_to_real) for item in value]
    if isinstance(value, str):
        return participant_to_real.get(value, message_to_real.get(value, value))
    return value


def _call_audit(
    model: str,
    endpoint: str,
    latency_ms: int,
    response: Mapping[str, Any],
) -> DeepSeekCallAudit:
    usage = response.get("usage")
    usage = usage if isinstance(usage, Mapping) else {}
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    fingerprint = response.get("system_fingerprint")
    return DeepSeekCallAudit(
        model=model,
        endpoint=endpoint.removeprefix(DEEPSEEK_BASE_URL),
        latency_ms=latency_ms,
        input_tokens=input_tokens if isinstance(input_tokens, int) else None,
        output_tokens=output_tokens if isinstance(output_tokens, int) else None,
        system_fingerprint=fingerprint if isinstance(fingerprint, str) else None,
    )
