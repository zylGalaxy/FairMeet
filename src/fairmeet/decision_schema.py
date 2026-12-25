"""Shared structural checks for normalized decisions, independent of evaluation files."""
from __future__ import annotations

import copy
import math
from typing import Any

from .decision import AgentAction, AgentDecision

DECISION_FIELDS = frozenset({"action", "missing_fields", "constraints", "hard_conflicts"})
GROUP_FIELDS = frozenset({"target_date", "target_time", "time_hint", "budget_max",
                          "preferred_cuisines", "excluded_cuisines", "max_outdoor_walk_meters"})
CONSTRAINT_FIELDS = frozenset({"group_constraints", "participants"})
PARTICIPANT_FIELDS = frozenset({"participant_id", "origin", "travel", "needs"})
TRAVEL_FIELDS = frozenset(
    {"primary_mode", "fallback_mode", "mode_policy", "evidence_message_ids"}
)
NEEDS_FIELDS = frozenset(
    {"max_travel_minutes", "max_taxi_cost_yuan", "max_taxi_distance_km"}
)
PREDICTION_ACTIONS = frozenset(action.value for action in AgentAction)


class PredictionSchemaError(ValueError):
    """Raised when a decision does not match the supported schema."""


def require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PredictionSchemaError(f"{field} must be a non-empty string")
    return value


def _require_positive_number(value: Any, field: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise PredictionSchemaError(f"{field} must be a positive number")
    return value


def _parse_travel(value: Any, *, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PredictionSchemaError(f"{field} must be an object")
    unknown = set(value) - TRAVEL_FIELDS
    if unknown:
        raise PredictionSchemaError(f"unknown travel fields: {', '.join(sorted(unknown))}")
    primary = require_string(value.get("primary_mode"), f"{field}.primary_mode")
    if primary not in {"metro", "taxi"}:
        raise PredictionSchemaError(f"{field}.primary_mode must be metro or taxi")
    fallback = value.get("fallback_mode")
    if fallback is not None and fallback not in {"metro", "taxi"}:
        raise PredictionSchemaError(f"{field}.fallback_mode must be metro, taxi, or null")
    if fallback == primary:
        raise PredictionSchemaError(f"{field}.fallback_mode must differ from primary_mode")
    policy = require_string(value.get("mode_policy"), f"{field}.mode_policy")
    if policy not in {"default", "fixed", "conditional", "last_resort"}:
        raise PredictionSchemaError(f"{field}.mode_policy is invalid")
    if policy == "fixed" and fallback is not None:
        raise PredictionSchemaError(f"{field}: fixed mode cannot define a fallback")
    evidence = value.get("evidence_message_ids", [])
    if not isinstance(evidence, list) or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        raise PredictionSchemaError(f"{field}.evidence_message_ids must be a list of strings")
    return {
        "primary_mode": primary,
        "fallback_mode": fallback,
        "mode_policy": policy,
        "evidence_message_ids": list(evidence),
    }


def _parse_needs(value: Any, *, field: str) -> dict[str, int | float]:
    if not isinstance(value, dict):
        raise PredictionSchemaError(f"{field} must be an object")
    unknown = set(value) - NEEDS_FIELDS
    if unknown:
        raise PredictionSchemaError(f"unknown needs fields: {', '.join(sorted(unknown))}")
    return {
        key: _require_positive_number(item, f"{field}.{key}")
        for key, item in value.items()
    }


def _parse_constraints(value: Any, *, row: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PredictionSchemaError(f"row {row}: constraints must be an object")
    unknown = set(value) - CONSTRAINT_FIELDS
    if unknown:
        raise PredictionSchemaError(
            f"row {row}: unknown constraints fields: {', '.join(sorted(unknown))}"
        )
    group = value.get("group_constraints", {})
    if not isinstance(group, dict):
        raise PredictionSchemaError(f"row {row}: constraints.group_constraints must be an object")
    participants = value.get("participants", [])
    if not isinstance(participants, list):
        raise PredictionSchemaError(f"row {row}: constraints.participants must be a list")
    normalized_participants: list[dict[str, Any]] = []
    seen_participants: set[str] = set()
    for index, participant in enumerate(participants, 1):
        if not isinstance(participant, dict):
            raise PredictionSchemaError(
                f"row {row}: constraints.participants[{index}] must be an object"
            )
        unknown_participant = set(participant) - PARTICIPANT_FIELDS
        if unknown_participant:
            raise PredictionSchemaError(
                f"row {row}: unknown participant fields: {', '.join(sorted(unknown_participant))}"
            )
        participant_id = require_string(
            participant.get("participant_id"),
            f"row {row}: constraints.participants[{index}].participant_id",
        )
        if participant_id in seen_participants:
            raise PredictionSchemaError(
                f"row {row}: duplicate participant_id {participant_id!r}"
            )
        seen_participants.add(participant_id)
        if "origin" in participant and participant["origin"] is not None:
            require_string(
                participant["origin"],
                f"row {row}: constraints.participants[{index}].origin",
            )
        normalized = {
            "participant_id": participant_id,
            "origin": participant.get("origin"),
        }
        if "travel" in participant:
            normalized["travel"] = _parse_travel(
                participant["travel"],
                field=f"row {row}: constraints.participants[{index}].travel",
            )
        if "needs" in participant:
            normalized["needs"] = _parse_needs(
                participant["needs"],
                field=f"row {row}: constraints.participants[{index}].needs",
            )
        normalized_participants.append(normalized)
    return {
        "group_constraints": copy.deepcopy(group),
        "participants": normalized_participants,
    }


def parse_agent_decision_payload(payload: Any, *, row: int = 1) -> AgentDecision:
    if not isinstance(payload, dict):
        raise PredictionSchemaError(f"row {row}: prediction must be an object")
    unknown = set(payload) - DECISION_FIELDS
    if unknown:
        raise PredictionSchemaError(
            f"row {row}: unknown prediction fields: {', '.join(sorted(unknown))}"
        )
    action_value = require_string(payload.get("action"), f"row {row}: action")
    if action_value not in PREDICTION_ACTIONS:
        raise PredictionSchemaError(
            f"row {row}: action must be one of {', '.join(sorted(PREDICTION_ACTIONS))}"
        )
    missing_fields = payload.get("missing_fields", [])
    if not isinstance(missing_fields, list) or not all(
        isinstance(field, str) and field.strip() for field in missing_fields
    ):
        raise PredictionSchemaError(f"row {row}: missing_fields must be a list of non-empty strings")
    if len(set(missing_fields)) != len(missing_fields):
        raise PredictionSchemaError(f"row {row}: missing_fields must not contain duplicates")
    constraints = _parse_constraints(payload.get("constraints", {}), row=row)
    conflicts = payload.get("hard_conflicts", [])
    if not isinstance(conflicts, list) or not all(isinstance(item, dict) for item in conflicts):
        raise PredictionSchemaError(f"row {row}: hard_conflicts must be a list of objects")
    return AgentDecision(
        action=AgentAction(action_value),
        missing_fields=tuple(missing_fields),
        constraints=constraints,
        hard_conflicts=tuple(copy.deepcopy(item) for item in conflicts),
        group_constraints=constraints["group_constraints"],
        participants=tuple(constraints["participants"]),
    )
