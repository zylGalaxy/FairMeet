"""Model-neutral decision contracts for chat extraction and evaluation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol

from .conversation import ConversationContext
from .extraction import ConstraintExtractor, ExtractedConstraints


class AgentAction(str, Enum):
    PLAN = "PLAN"
    ASK_CLARIFICATION = "ASK_CLARIFICATION"
    RESPOND = "RESPOND"
    READ_MORE = "READ_MORE"
    IGNORE = "IGNORE"


@dataclass(frozen=True, slots=True)
class AgentDecision:
    """The output contract shared by model and fixture backends.

    ``constraints`` is intentionally retained for backwards compatibility
    with the QQ shadow extractor, which stores an ``ExtractedConstraints``
    instance there.  Model-facing/evaluation backends may instead store a
    JSON-shaped mapping with ``group_constraints`` and ``participants``.  The
    explicit fields below make the normalized shape available without
    forcing existing callers to change their construction code.
    """

    action: AgentAction
    missing_fields: tuple[str, ...] = ()
    constraints: ExtractedConstraints | Mapping[str, Any] | None = None
    hard_conflicts: tuple[Mapping[str, Any], ...] = ()
    group_constraints: Mapping[str, Any] = field(default_factory=dict)
    participants: tuple[Mapping[str, Any], ...] = ()
    response_text: str | None = None
    memory_operations: tuple[Mapping[str, Any], ...] = ()
    context_start_message_id: str | None = None

    def __post_init__(self) -> None:
        """Normalize the mapping form while preserving legacy extractor data."""

        if isinstance(self.constraints, Mapping):
            mapping = self.constraints
            nested_group = mapping.get("group_constraints", {})
            nested_participants = mapping.get("participants", ())
            if not self.group_constraints and isinstance(nested_group, Mapping):
                object.__setattr__(self, "group_constraints", dict(nested_group))
            if not self.participants and isinstance(nested_participants, (list, tuple)):
                object.__setattr__(
                    self,
                    "participants",
                    tuple(item for item in nested_participants if isinstance(item, Mapping)),
                )
        elif isinstance(self.constraints, ExtractedConstraints):
            # This is a derived view only; ``constraints`` remains the original
            # typed object used by the QQ shadow runtime.
            if not self.group_constraints:
                object.__setattr__(
                    self,
                    "group_constraints",
                    _extractor_group_constraints(self.constraints),
                )
            if not self.participants:
                object.__setattr__(
                    self,
                    "participants",
                    _extractor_participants(self.constraints),
                )
        if self.context_start_message_id is not None and not self.context_start_message_id.strip():
            raise ValueError("context_start_message_id must be non-empty when provided")


def _extractor_group_constraints(constraints: ExtractedConstraints) -> dict[str, Any]:
    """Project the legacy extractor object into the normalized JSON shape."""

    result: dict[str, Any] = {
        "budget_max": constraints.budget_per_person,
        "target_time": constraints.meeting_at.isoformat() if constraints.meeting_at else None,
        "target_date": constraints.target_date.isoformat() if constraints.target_date else None,
        "time_hint": constraints.time_hint,
        "excluded_cuisines": list(constraints.excluded_cuisines),
        "preferred_cuisines": list(constraints.preferred_cuisines),
        "max_outdoor_walk_meters": constraints.max_outdoor_walk_meters,
    }
    return {key: value for key, value in result.items() if value is not None}


def _extractor_participants(constraints: ExtractedConstraints) -> tuple[Mapping[str, Any], ...]:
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
                    if participant.primary_mode == "taxi" or participant.fallback_mode == "taxi"
                    else {}
                ),
            },
        }
        for participant in constraints.participants
    )


def decision_constraints(decision: AgentDecision) -> dict[str, Any]:
    """Return a defensive, JSON-shaped view of a decision's core state."""

    if isinstance(decision.constraints, Mapping):
        group = decision.constraints.get("group_constraints", decision.group_constraints)
        participants = decision.constraints.get("participants", decision.participants)
    else:
        group = decision.group_constraints
        participants = decision.participants
    return {
        "group_constraints": dict(group) if isinstance(group, Mapping) else {},
        "participants": [dict(item) for item in participants if isinstance(item, Mapping)],
    }


class DecisionBackend(Protocol):
    """Future LLM backends implement this single model-visible operation."""

    def predict(self, context: ConversationContext) -> AgentDecision: ...


class ExtractorDecisionBackend:
    """Adapt the existing deterministic extractor to the decision contract."""

    _bare_mention = re.compile(r"^@FairMeet\s*[。，、.!！？?]*$")
    _missing_field_names = {
        "至少两位参与者的出发地": "participants.*.origin",
        "聚餐日期和时间": "group_constraints.target_time",
        "人均预算": "group_constraints.budget_max",
    }

    def __init__(self, extractor: ConstraintExtractor) -> None:
        self.extractor = extractor

    def predict(self, context: ConversationContext) -> AgentDecision:
        constraints = self.extractor.extract(context)
        trigger = context.trigger_message
        # Sim-1K's false-positive cases intentionally contain a bare mention.
        # A real backend can replace this policy; it is kept here so the
        # fixture baseline has an explicit, deterministic action rule.
        if trigger is None:
            return AgentDecision(AgentAction.IGNORE, constraints=constraints)
        if self._bare_mention.fullmatch(trigger.content.strip()):
            return AgentDecision(AgentAction.IGNORE, constraints=constraints)
        missing_fields = tuple(
            self._missing_field_names.get(field, field)
            for field in constraints.missing_fields
        )
        action = AgentAction.ASK_CLARIFICATION if missing_fields else AgentAction.PLAN
        return AgentDecision(action, missing_fields, constraints)


def backend_from_extractor(extractor: ConstraintExtractor) -> ExtractorDecisionBackend:
    """Named factory useful to callers and future CLI backend selection."""

    return ExtractorDecisionBackend(extractor)
