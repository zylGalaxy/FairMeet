"""Deterministic Sim-1K execution and scoring."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..decision import AgentAction, AgentDecision, DecisionBackend, ExtractorDecisionBackend, decision_constraints
from ..extraction import FixtureChatExtractor
from .sim_adapter import (
    DEFAULT_SPLITS,
    RequestTokenMapping,
    SimEvaluationCase,
    SimDatasetError,
    load_request_token_mapping,
    load_sim_dataset,
)
from .predictions import FileDecisionBackend


_ACTION_ORDER = tuple(action.value for action in AgentAction)
SIMPLE_CATEGORIES = frozenset({"A_clean_dining", "K_false_positive"})
COMPLEX_CATEGORIES = frozenset(
    {
        "B_normal_noise",
        "C_high_noise",
        "D_mixed_message",
        "E_correction_supersession",
        "F_contextual_ellipsis",
        "G_repetition_meme",
        "H_multi_topic",
        "I_temporal_stale",
        "J_multiple_meal_sessions",
        "L_missing_conflict",
    }
)


def _confusion(records: Sequence[tuple[str, str]]) -> dict[str, dict[str, int]]:
    counts = Counter(records)
    return {
        expected: {predicted: counts[(expected, predicted)] for predicted in _ACTION_ORDER}
        for expected in _ACTION_ORDER
    }


def _missing_stats(
    cases: Sequence[SimEvaluationCase],
    predictions: Sequence[tuple[str, ...]],
) -> dict[str, Any]:
    gold_fields = Counter(
        field
        for case in cases
        for field in case.gold.missing_required_fields
    )
    predicted_fields = Counter(field for fields in predictions for field in fields)
    exact_matches = sum(
        tuple(case.gold.missing_required_fields) == tuple(predicted)
        for case, predicted in zip(cases, predictions)
    )
    gold_positive_exact_matches = sum(
        bool(case.gold.missing_required_fields)
        and tuple(case.gold.missing_required_fields) == tuple(predicted)
        for case, predicted in zip(cases, predictions)
    )
    return {
        "gold_cases": sum(bool(case.gold.missing_required_fields) for case in cases),
        "predicted_cases": sum(bool(fields) for fields in predictions),
        "exact_match_cases": exact_matches,
        "gold_positive_exact_match_cases": gold_positive_exact_matches,
        "gold_field_counts": {key: gold_fields[key] for key in sorted(gold_fields)},
        "predicted_field_counts": {key: predicted_fields[key] for key in sorted(predicted_fields)},
    }


def _jsonable(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _origin_value(value: Any) -> str | None:
    """Reduce a prediction/Hidden Space origin to a comparable text value."""

    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Mapping):
        for key in ("raw_text", "place_name", "station", "name"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        station = value.get("canonical_station")
        if isinstance(station, Mapping):
            candidate = station.get("name")
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
    return None


def _gold_origins(case: SimEvaluationCase) -> dict[str, str | None]:
    if not bool(case.gold.raw.get("active_meal_plan")):
        return {}
    result: dict[str, str | None] = {}
    participants = case.hidden_space.get("participants", [])
    if not isinstance(participants, list):
        return result
    for participant in participants:
        if not isinstance(participant, Mapping):
            continue
        participant_id = participant.get("participant_id")
        if isinstance(participant_id, str) and participant_id.strip():
            result[participant_id] = _origin_value(participant.get("origin"))
    return result


def _predicted_origins(decision: AgentDecision) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for participant in decision_constraints(decision).get("participants", []):
        participant_id = participant.get("participant_id")
        if isinstance(participant_id, str) and participant_id.strip():
            result[participant_id] = _origin_value(participant.get("origin"))
    return result


def _group_state_pair(
    case: SimEvaluationCase,
    decision: AgentDecision,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Normalize inactive benchmark placeholders into an actually empty state."""

    gold = dict(case.gold.constraints)
    predicted_value = decision_constraints(decision).get("group_constraints", {})
    predicted = dict(predicted_value) if isinstance(predicted_value, Mapping) else {}
    if not bool(case.gold.raw.get("active_meal_plan")):
        gold = {}
        predicted = {
            key: value
            for key, value in predicted.items()
            if value is not None and value != [] and value != {}
        }
    return gold, predicted


def _group_constraint_metrics(cases: Sequence[SimEvaluationCase], decisions: Sequence[AgentDecision]) -> dict[str, Any]:
    exact = 0
    gold_fields = 0
    predicted_fields = 0
    matched_fields = 0
    for case, decision in zip(cases, decisions):
        gold, predicted = _group_state_pair(case, decision)
        if predicted == gold:
            exact += 1
        gold_items = {(_key, _jsonable(value)) for _key, value in gold.items()}
        predicted_items = {(_key, _jsonable(value)) for _key, value in predicted.items()}
        gold_fields += len(gold_items)
        predicted_fields += len(predicted_items)
        matched_fields += len(gold_items & predicted_items)
    precision = matched_fields / predicted_fields if predicted_fields else 0.0
    recall = matched_fields / gold_fields if gold_fields else 0.0
    return {
        "exact_match_cases": exact,
        "exact_match_accuracy": exact / len(cases) if cases else 0.0,
        "gold_field_count": gold_fields,
        "predicted_field_count": predicted_fields,
        "matched_field_count": matched_fields,
        "field_precision": precision,
        "field_recall": recall,
        "field_f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
    }


def _state_metrics(cases: Sequence[SimEvaluationCase], decisions: Sequence[AgentDecision]) -> dict[str, Any]:
    group = _group_constraint_metrics(cases, decisions)
    origin_exact = 0
    conflict_exact = 0
    state_exact = 0
    for case, decision in zip(cases, decisions):
        gold_group, predicted_group = _group_state_pair(case, decision)
        origins_match = _predicted_origins(decision) == _gold_origins(case)
        conflicts_match = list(decision.hard_conflicts) == list(case.gold.hard_conflicts)
        origin_exact += origins_match
        conflict_exact += conflicts_match
        state_exact += bool(
            predicted_group == gold_group
            and origins_match
            and conflicts_match
        )
    total = len(cases)
    return {
        "group_constraints": group,
        "participants_origins_exact_match_cases": origin_exact,
        "participants_origins_exact_accuracy": origin_exact / total if total else 0.0,
        "hard_conflicts_exact_match_cases": conflict_exact,
        "hard_conflicts_exact_accuracy": conflict_exact / total if total else 0.0,
        "core_state_exact_match_cases": state_exact,
        "core_state_exact_accuracy": state_exact / total if total else 0.0,
    }


def _summary(
    cases: Sequence[SimEvaluationCase],
    decisions: Sequence[AgentDecision],
) -> dict[str, Any]:
    predicted_actions = [
        decision.action.value if isinstance(decision.action, AgentAction) else str(decision.action)
        for decision in decisions
    ]
    predicted_missing = [tuple(decision.missing_fields) for decision in decisions]
    records = [(case.gold.expected_action, predicted) for case, predicted in zip(cases, predicted_actions)]
    correct = sum(expected == predicted for expected, predicted in records)
    total = len(cases)
    return {
        "total": total,
        "correct": correct,
        "action_accuracy": correct / total if total else 0.0,
        "confusion": _confusion(records),
        "missing_fields": _missing_stats(cases, predicted_missing),
        "state": _state_metrics(cases, decisions),
    }


def evaluate_cases(
    cases: Sequence[SimEvaluationCase],
    backend: DecisionBackend,
    *,
    request_tokens: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run a backend with labels kept outside its input and return metrics."""

    decisions: list[AgentDecision] = []
    expected_conversation_ids = [case.context.conversation_id for case in cases]
    model_contexts = []
    if request_tokens is None:
        model_contexts = [case.context for case in cases]
        expected_backend_ids = [case.context.conversation_id for case in cases]
    else:
        token_map = dict(request_tokens)
        if set(token_map) != set(expected_conversation_ids):
            missing = sorted(set(expected_conversation_ids) - set(token_map))
            extra = sorted(set(token_map) - set(expected_conversation_ids))
            details: list[str] = []
            if missing:
                details.append(f"token mapping missing samples: {', '.join(missing)}")
            if extra:
                details.append(f"token mapping has extra samples: {', '.join(extra)}")
            raise SimDatasetError("; ".join(details))
        expected_backend_ids = [token_map[case.context.conversation_id] for case in cases]
        if len(set(expected_backend_ids)) != len(expected_backend_ids):
            raise SimDatasetError("token mapping contains duplicate request tokens")
        model_contexts = [
            replace(case.context, conversation_id=token_map[case.context.conversation_id], source="visible")
            for case in cases
        ]
    validate_ids = getattr(backend, "validate_request_tokens", None)
    if not callable(validate_ids):
        validate_ids = getattr(backend, "validate_conversation_ids", None)
    if callable(validate_ids):
        validate_ids(expected_backend_ids)
    for case, model_context in zip(cases, model_contexts):
        # This is intentionally the only object supplied to the backend.  In
        # particular, never pass the SimEvaluationCase itself: it owns gold,
        # hidden_space, and generation_trace for the scorer only.
        decision = backend.predict(model_context)
        if not isinstance(decision, AgentDecision):
            raise TypeError(f"backend returned {type(decision).__name__}, expected AgentDecision")
        action = decision.action.value if isinstance(decision.action, AgentAction) else str(decision.action)
        if action not in _ACTION_ORDER:
            raise ValueError(f"backend returned unsupported action {action!r} for {case.sample_id}")
        decisions.append(decision)

    result = _summary(cases, decisions)
    result["by_split"] = {}
    split_order: list[str] = []
    for case in cases:
        if case.split not in split_order:
            split_order.append(case.split)
    for split in split_order:
        indexes = [index for index, case in enumerate(cases) if case.split == split]
        split_cases = [cases[index] for index in indexes]
        split_decisions = [decisions[index] for index in indexes]
        result["by_split"][split] = _summary(split_cases, split_decisions)
    result["by_category"] = {}
    categories: list[str] = []
    for case in cases:
        if case.metadata.category not in categories:
            categories.append(case.metadata.category)
    for category in categories:
        indexes = [index for index, case in enumerate(cases) if case.metadata.category == category]
        result["by_category"][category] = _summary(
            [cases[index] for index in indexes],
            [decisions[index] for index in indexes],
        )
    result["by_difficulty"] = {}
    for difficulty in ("simple", "complex"):
        indexes = [
            index
            for index, case in enumerate(cases)
            if (
                "simple"
                if case.metadata.category in SIMPLE_CATEGORIES
                else "complex"
            ) == difficulty
        ]
        if indexes:
            result["by_difficulty"][difficulty] = _summary(
                [cases[index] for index in indexes],
                [decisions[index] for index in indexes],
            )
    # Keep explicit gate names alongside the generic difficulty view so an
    # acceptance report cannot accidentally fold K into complex.
    result["by_gate"] = {
        "simple": result["by_difficulty"].get("simple", _summary([], [])),
        "complex": result["by_difficulty"].get("complex", _summary([], [])),
    }
    result["simple_gate"] = result["by_gate"]["simple"]
    result["complex_gate"] = result["by_gate"]["complex"]
    return result


def run_sim_benchmark(
    dataset: str,
    *,
    splits: Sequence[str] = DEFAULT_SPLITS,
    backend: DecisionBackend | None = None,
    predictions: str | Path | None = None,
    prediction_file: str | Path | None = None,
    mapping: str | Path | None = None,
) -> dict[str, Any]:
    """Load Sim-1K and evaluate a supplied backend or the fixture baseline."""

    cases = load_sim_dataset(dataset, splits)
    if predictions is not None and prediction_file is not None:
        raise ValueError("predictions and prediction_file cannot both be supplied")
    prediction_path = predictions if predictions is not None else prediction_file
    if backend is not None and prediction_path is not None:
        raise ValueError("backend and predictions cannot both be supplied")
    token_mapping: RequestTokenMapping | None = None
    if prediction_path is not None:
        if mapping is None:
            raise ValueError("mapping is required when scoring predictions")
        token_mapping = load_request_token_mapping(mapping)
        token_mapping.validate_conversation_ids(case.context.conversation_id for case in cases)
    selected_backend = backend
    if selected_backend is None and prediction_path is not None:
        selected_backend = FileDecisionBackend(
            prediction_path,
            expected_request_tokens=token_mapping.request_tokens if token_mapping is not None else (),
        )
    selected_backend = selected_backend or ExtractorDecisionBackend(FixtureChatExtractor())
    result = evaluate_cases(
        cases,
        selected_backend,
        request_tokens=token_mapping.conversation_to_token if token_mapping is not None else None,
    )
    result["dataset"] = str(dataset)
    result["splits"] = list(splits)
    result["backend"] = type(selected_backend).__name__
    return result
