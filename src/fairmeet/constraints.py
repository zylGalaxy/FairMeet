"""Parse chat constraints once for the meal service and legacy shadow."""
from __future__ import annotations

from datetime import date, datetime
import math
from typing import Any, Mapping

from .decision import AgentAction, AgentDecision
from .extraction import ExtractedConstraints, ExtractedParticipant
from .models import Participant, PlanningRequest, TravelPreference, Weather


def planning_request(constraints: ExtractedConstraints, resolved_weather: Weather | None = None) -> PlanningRequest:
    return PlanningRequest(
        participants=tuple(
            Participant(
                item.name,
                item.station,
                item.max_travel_minutes,
                travel=TravelPreference(
                    primary_mode=item.primary_mode,
                    fallback_mode=item.fallback_mode,
                    mode_policy=item.mode_policy,
                    max_taxi_cost_yuan=item.max_taxi_cost_yuan,
                    max_taxi_distance_km=item.max_taxi_distance_km,
                ),
            )
            for item in constraints.participants
        ),
        meeting_at=constraints.meeting_at,
        budget_per_person=constraints.budget_per_person,
        weather=resolved_weather,
        preferred_cuisines=constraints.preferred_cuisines,
        excluded_cuisines=constraints.excluded_cuisines,
        max_outdoor_walk_meters=constraints.max_outdoor_walk_meters,
        target_date=constraints.target_date,
        time_hint=constraints.time_hint,
    )


def constraints_from_decision(decision: AgentDecision) -> ExtractedConstraints:
    """Extract typed requirements from the current semantic state.

    Required planning fields are checked again locally.  A model cannot force
    planning with missing origins or unresolved hard conflicts. Time and budget
    may remain unknown during the initial area shortlist.
    """

    group = decision.group_constraints
    target_time = _decision_datetime(group.get("target_time"))
    target_date = date.fromisoformat(group["target_date"]) if group.get("target_date") else None
    time_hint = group.get("time_hint")
    budget = _decision_positive_int(group.get("budget_max"), "budget_max")
    outdoor_walk = _decision_positive_int(
        group.get("max_outdoor_walk_meters"),
        "max_outdoor_walk_meters",
    )
    preferred = _decision_string_tuple(group.get("preferred_cuisines", ()), "preferred_cuisines")
    excluded = _decision_string_tuple(group.get("excluded_cuisines", ()), "excluded_cuisines")
    # The model's missing_fields is an explanation hint, not ground truth.
    # Recompute required gaps from its final semantic state so a stale or
    # contradictory hint cannot override values the model actually extracted.
    missing: list[str] = []
    participants: list[ExtractedParticipant] = []
    origin_missing = False
    for raw in decision.participants:
        participant_id = raw.get("participant_id")
        if not isinstance(participant_id, str) or not participant_id.strip():
            raise ValueError("decision participant_id must be a non-empty string")
        origin = raw.get("origin")
        if not isinstance(origin, str) or not origin.strip():
            origin_missing = True
            origin = ""
        travel = raw.get("travel", {})
        if not isinstance(travel, Mapping):
            raise ValueError("decision participant travel must be an object")
        needs = raw.get("needs", {})
        if not isinstance(needs, Mapping):
            raise ValueError("decision participant needs must be an object")
        primary = travel.get("primary_mode", "metro")
        fallback = travel.get("fallback_mode")
        policy = travel.get("mode_policy", "default")
        evidence = travel.get("evidence_message_ids", ())
        if primary not in {"metro", "taxi"}:
            raise ValueError("decision primary_mode is invalid")
        if fallback not in {None, "metro", "taxi"} or fallback == primary:
            raise ValueError("decision fallback_mode is invalid")
        if policy not in {"default", "fixed", "conditional", "last_resort"}:
            raise ValueError("decision mode_policy is invalid")
        if not isinstance(evidence, (list, tuple)) or not all(
            isinstance(item, str) and item.strip() for item in evidence
        ):
            raise ValueError("decision evidence_message_ids are invalid")
        participants.append(
            ExtractedParticipant(
                participant_id,
                origin,
                _decision_positive_int(needs.get("max_travel_minutes"), "max_travel_minutes"),
                primary,
                fallback,
                policy,
                _decision_positive_number(needs.get("max_taxi_cost_yuan"), "max_taxi_cost_yuan"),
                _decision_positive_number(needs.get("max_taxi_distance_km"), "max_taxi_distance_km"),
                tuple(evidence),
            )
        )

    if len(participants) < 2 or origin_missing:
        missing.append("participants.*.origin")
    if decision.hard_conflicts:
        missing.append("hard_conflicts")
    soft_gaps = {"group_constraints.target_time", "group_constraints.budget_max"}
    if decision.action == AgentAction.ASK_CLARIFICATION and not missing and not (
        decision.missing_fields and set(decision.missing_fields) <= soft_gaps
    ):
        missing.append("clarification_required")
    return ExtractedConstraints(
        tuple(participants),
        target_time,
        budget,
        preferred,
        excluded,
        outdoor_walk,
        tuple(dict.fromkeys(missing)),
        target_date,
        time_hint,
    )


def _decision_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("target_time must be an ISO 8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("target_time must be an ISO 8601 string") from exc
    if parsed.tzinfo is None:
        raise ValueError("target_time must be timezone-aware")
    return parsed


def _decision_positive_number(value: Any, field: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return value


def _decision_positive_int(value: Any, field: str) -> int | None:
    number = _decision_positive_number(value, field)
    if number is None:
        return None
    if isinstance(number, float) and not number.is_integer():
        raise ValueError(f"{field} must be a whole number")
    return int(number)


def _decision_string_tuple(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise ValueError(f"{field} must be a list of strings")
    return tuple(dict.fromkeys(item.strip() for item in value))
