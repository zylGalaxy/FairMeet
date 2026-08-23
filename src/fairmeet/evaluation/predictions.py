"""Strict, auditable JSONL prediction backend for Sim-1K runs.

The file format is deliberately smaller than a benchmark row.  It contains
only an opaque request token and the decision/state emitted by an executor (for
example a Luna Max sub-agent).  Gold, Hidden Space, and generation metadata
are never accepted in this file.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..conversation import ConversationContext
from ..decision import AgentAction, AgentDecision, DecisionBackend


PREDICTION_FIELDS = frozenset(
    {"request_token", "action", "missing_fields", "constraints", "hard_conflicts"}
)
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
    """Raised when a prediction JSONL file is not exactly the supported schema."""


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PredictionSchemaError(f"duplicate JSON field {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise PredictionSchemaError(f"non-standard JSON number {value!r} is not allowed")


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PredictionSchemaError(f"{field} must be a non-empty string")
    return value


def _require_positive_number(value: Any, field: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise PredictionSchemaError(f"{field} must be a positive number")
    return value


def _parse_travel(value: Any, *, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PredictionSchemaError(f"{field} must be an object")
    unknown = set(value) - TRAVEL_FIELDS
    if unknown:
        raise PredictionSchemaError(f"unknown travel fields: {', '.join(sorted(unknown))}")
    primary = _require_string(value.get("primary_mode"), f"{field}.primary_mode")
    if primary not in {"metro", "taxi"}:
        raise PredictionSchemaError(f"{field}.primary_mode must be metro or taxi")
    fallback = value.get("fallback_mode")
    if fallback is not None and fallback not in {"metro", "taxi"}:
        raise PredictionSchemaError(f"{field}.fallback_mode must be metro, taxi, or null")
    if fallback == primary:
        raise PredictionSchemaError(f"{field}.fallback_mode must differ from primary_mode")
    policy = _require_string(value.get("mode_policy"), f"{field}.mode_policy")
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
        participant_id = _require_string(
            participant.get("participant_id"),
            f"row {row}: constraints.participants[{index}].participant_id",
        )
        if participant_id in seen_participants:
            raise PredictionSchemaError(
                f"row {row}: duplicate participant_id {participant_id!r}"
            )
        seen_participants.add(participant_id)
        if "origin" in participant and participant["origin"] is not None:
            _require_string(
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


def _parse_prediction(payload: Any, *, row: int) -> tuple[str, AgentDecision]:
    if not isinstance(payload, dict):
        raise PredictionSchemaError(f"row {row}: prediction must be an object")
    unknown = set(payload) - PREDICTION_FIELDS
    if unknown:
        raise PredictionSchemaError(
            f"row {row}: unknown prediction fields: {', '.join(sorted(unknown))}"
        )
    request_token = _require_string(payload.get("request_token"), f"row {row}: request_token")
    action_value = _require_string(payload.get("action"), f"row {row}: action")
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
    decision = AgentDecision(
        action=AgentAction(action_value),
        missing_fields=tuple(missing_fields),
        constraints=constraints,
        hard_conflicts=tuple(copy.deepcopy(item) for item in conflicts),
        group_constraints=constraints["group_constraints"],
        participants=tuple(constraints["participants"]),
    )
    return request_token, decision


class FileDecisionBackend:
    """Serve one strict prediction per opaque request token from JSONL.

    ``expected_request_tokens`` is optional for direct use, but the Sim
    runner always supplies it.  Supplying it makes missing and extra samples a
    preflight error instead of allowing a partial benchmark to look valid.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        expected_request_tokens: Iterable[str] | None = None,
        expected_conversation_ids: Iterable[str] | None = None,
        expected_ids: Iterable[str] | None = None,
    ) -> None:
        self.path = Path(path)
        self._predictions = self._load()
        provided_expected = [
            value
            for value in (expected_request_tokens, expected_conversation_ids, expected_ids)
            if value is not None
        ]
        if len(provided_expected) > 1:
            raise PredictionSchemaError(
                "only one expected request-token iterable may be supplied"
            )
        expected = provided_expected[0] if provided_expected else None
        if expected is not None:
            self.validate_request_tokens(expected)

    def _load(self) -> dict[str, AgentDecision]:
        if not self.path.is_file():
            raise PredictionSchemaError(f"prediction file not found: {self.path}")
        predictions: dict[str, AgentDecision] = {}
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise PredictionSchemaError(f"cannot read prediction file {self.path}: {exc}") from exc
        for row, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                payload = json.loads(
                    line,
                    object_pairs_hook=_no_duplicate_keys,
                    parse_constant=_reject_constant,
                )
            except PredictionSchemaError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: {exc}") from exc
            except json.JSONDecodeError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: invalid JSON: {exc.msg}") from exc
            try:
                request_token, decision = _parse_prediction(payload, row=row)
            except PredictionSchemaError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: {exc}") from exc
            if request_token in predictions:
                raise PredictionSchemaError(
                    f"{self.path}:{row}: duplicate request_token {request_token!r}"
                )
            predictions[request_token] = decision
        if not predictions:
            raise PredictionSchemaError(f"prediction file is empty: {self.path}")
        return predictions

    @property
    def request_tokens(self) -> tuple[str, ...]:
        return tuple(self._predictions)

    def validate_request_tokens(self, expected: Iterable[str]) -> None:
        expected_list = list(expected)
        expected_set = set(expected_list)
        if len(expected_list) != len(expected_set):
            raise PredictionSchemaError("expected request tokens contain duplicates")
        actual_set = set(self._predictions)
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        if missing or extra:
            details: list[str] = []
            if missing:
                details.append(f"missing samples: {', '.join(missing)}")
            if extra:
                details.append(f"extra samples: {', '.join(extra)}")
            raise PredictionSchemaError("; ".join(details))

    # Compatibility aliases for callers of the first pre-token contract.
    @property
    def conversation_ids(self) -> tuple[str, ...]:
        return self.request_tokens

    def validate_conversation_ids(self, expected: Iterable[str]) -> None:
        self.validate_request_tokens(expected)

    def predict(self, context: ConversationContext) -> AgentDecision:
        request_token = _require_string(context.conversation_id, "context.request_token")
        try:
            # Do not let a caller mutate the cached row and affect later
            # predictions in the same evaluation process.
            return copy.deepcopy(self._predictions[request_token])
        except KeyError as exc:
            raise PredictionSchemaError(
                f"prediction missing for request_token {request_token!r}"
            ) from exc
